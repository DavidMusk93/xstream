#!/usr/bin/env python3
"""Backfill the ijavtorrent actress catalog that page-1-only syncs never saw.

ijav actress pages are paginated (`?page=N`, ~20-24 cards) and the default
order is arbitrary, while `sync_titles.fetch_star_page` walks only the newest
few pages per run (enough to catch releases, not the backlog). Measured
2026-12-13: 5016 ijav codes vs 1888 stored rows across 83 stars.

This script walks each star's listing deeply (newest-first), applies the same
checks as sync (`_drop_blacklisted`, `_drop_misattributed`, `>=1080p` magnet
policy; work categories are unrestricted), downloads covers, and writes
through the normal `TitleSyncSink`, so the DB contract is unchanged
(blacklist skips, cover requirements, attribution evidence).

Usage:
  set -a; . /etc/xstream.env; set +a
  # plan only (no writes, no cover downloads):
  uv run python scripts/backfill_ijav_catalog.py --dry-run
  # one actress, up to 10 pages:
  uv run python scripts/backfill_ijav_catalog.py --stars MIKR-138 --max-pages 10
  # everything, bounded per star (resumable — re-running skips known codes):
  uv run python scripts/backfill_ijav_catalog.py --max-pages 40 --limit 200

Safe to interrupt and re-run: known codes are skipped, writes are idempotent.
`/api/stars` refreshes on its own (30 min TTL, or the next write that
invalidates it); restart xstream-backend to prewarm the new payload at once.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import db  # noqa: E402
from core.logger import get_logger  # noqa: E402
from scrapers.v2.cover_utils import download_covers_batch  # noqa: E402
from scrapers.v2.fetchers import HttpxFetcher  # noqa: E402
from scrapers.v2.schemas import StarConfig  # noqa: E402
from scrapers.v2.sinks import TitleSyncSink  # noqa: E402
from scrapers.v2.tasks.sync_titles import (  # noqa: E402
    COVER_DOWNLOAD_CONCURRENCY,
    IJAV_DEEP_MAX_PAGES,
    _drop_blacklisted,
    _drop_misattributed,
    fetch_star_page,
)

log = get_logger("backfill-ijav")


def _load_stars(path: str, only: set[str]) -> list[StarConfig]:
    config = json.load(open(path, encoding="utf-8"))
    stars = []
    for s in config.get("stars", []):
        if only and s["code"].upper() not in only:
            continue
        stars.append(StarConfig(
            name=s["name"], code=s["code"], jp=s.get("jp", ""),
            handle=s.get("handle", ""), star_page_url=s.get("star_page_url", ""),
            sync_query=s.get("sync_query", ""),
        ))
    return stars


async def main() -> int:
    ap = argparse.ArgumentParser(description="Backfill the paginated ijav catalog")
    ap.add_argument("--config", default=os.path.join(ROOT, "config.json"))
    ap.add_argument("--stars", default="", help="comma-separated star codes")
    ap.add_argument("--max-pages", type=int, default=IJAV_DEEP_MAX_PAGES)
    ap.add_argument("--limit", type=int, default=0, help="max NEW titles written per star (0 = all)")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true", help="report only, no covers/writes")
    ap.add_argument("--sleep", type=float, default=0.5, help="pause between stars (seconds)")
    args = ap.parse_args()

    only = {c.strip().upper() for c in args.stars.split(",") if c.strip()}
    stars = _load_stars(args.config, only)
    if not stars:
        print("no matching stars in config", file=sys.stderr)
        return 2

    db.init_schema()
    conn = db._conn()
    try:
        star_id_map = {
            code: sid
            for sid, code in conn.execute("SELECT id, code FROM stars").fetchall()
        }
    finally:
        conn.close()
    missing = [s.code for s in stars if s.code not in star_id_map]
    if missing:
        print(
            "stars not in DB yet (run a sync first): " + ", ".join(missing),
            file=sys.stderr,
        )
        stars = [s for s in stars if s.code in star_id_map]
        if not stars:
            return 2
    existing_codes = db.load_all_title_codes()
    blacklisted = db.load_blacklisted_codes()

    totals = {"stars": 0, "found": 0, "new_codes": 0, "written": 0, "no_magnet": 0, "failed": 0}
    sem = asyncio.Semaphore(args.concurrency)

    async with HttpxFetcher() as fetcher:
        for i, star in enumerate(stars, 1):
            if not star.star_page_url:
                continue
            star_id = star_id_map[star.code]
            known = {c.upper() for sid, c in existing_codes if sid == star_id}
            known |= {c.upper() for sid, c in blacklisted if sid == star_id}
            try:
                # Walk the full listing (bounded by --max-pages) rather than
                # stopping at the first page of already-known codes: deep
                # catalog pages can still hold newly allowed category works.
                items = await fetch_star_page(
                    fetcher, star, sem, known_codes=None, max_pages=args.max_pages
                )
            except Exception as exc:  # noqa: BLE001 - one star must not stop the sweep
                totals["failed"] += 1
                print(f"[{i}/{len(stars)}] {star.name}: fetch failed: {type(exc).__name__}: {exc}")
                await asyncio.sleep(args.sleep)
                continue

            totals["stars"] += 1
            totals["found"] += len(items)
            items = _drop_blacklisted(items, star_id, blacklisted)
            items = await _drop_misattributed(fetcher, star, items, existing_codes, star_id)
            new_items = [it for it in items if (star_id, it.code) not in existing_codes]
            totals["new_codes"] += len(new_items)

            eligible = [
                it for it in new_items
                if any(TitleSyncSink._meets_min(m) and m.magnet for m in it.magnets)
            ]
            totals["no_magnet"] += len(new_items) - len(eligible)
            if args.limit:
                eligible = eligible[: args.limit]

            print(
                f"[{i}/{len(stars)}] {star.name}: ijav {len(items)} kept, "
                f"{len(new_items)} unknown, {len(eligible)} eligible (>=1080p)"
                + ("  [dry-run]" if args.dry_run else "")
            )
            if args.dry_run or not eligible:
                await asyncio.sleep(args.sleep)
                continue

            cover_map = await download_covers_batch(
                [(it.code, it.cover_url or "") for it in eligible],
                concurrency=COVER_DOWNLOAD_CONCURRENCY, fetcher=fetcher,
            )
            sink = TitleSyncSink(star_id=star_id, star_code=star.code, star_name=star.name)
            result = await sink.write_batch(eligible, {it.code for it in eligible}, cover_map)
            totals["written"] += int(result.get("new") or 0)
            print(
                f"    wrote {result.get('new', 0)} new / {result.get('updated', 0)} updated"
                f" (skipped no_cover={result.get('skipped_no_cover', 0)},"
                f" bad_cover={result.get('skipped_bad_cover', 0)})"
            )
            await asyncio.sleep(args.sleep)

    print(
        "\nbackfill summary: stars={stars} ijav_kept={found} unknown={new_codes}"
        " written={written} sub_1080p={no_magnet} failed={failed}".format(**totals)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
