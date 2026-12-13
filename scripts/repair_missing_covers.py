#!/usr/bin/env python3
"""Repair titles that have no cover blob and no exported JPEG.

`/api/stars` lists every playable row, so a coverless row makes the shelf
request `/api/cover/{code}` -> 404 -> broken image. The sync now refuses to
write such rows (see `TitleSyncSink.write_batch`), but existing ones still
need a real cover.

For each such title: download `cover_url` (DMM CDN fallback included, retried),
store the blob in `title_covers`, export the full/thumb/mid JPEG + WebP mirrors
to `images/titles/{code}/`, and clear any `no_cover` blacklist entry.

Usage:
  set -a; . /etc/xstream.env; set +a
  uv run python scripts/repair_missing_covers.py --dry-run
  uv run python scripts/repair_missing_covers.py
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import db  # noqa: E402
from core.logger import get_logger  # noqa: E402
from scrapers.v2.cover_utils import _download_one_cover, download_covers_batch  # noqa: E402

log = get_logger("repair-covers")


def _load_coverless(limit: int) -> list[tuple[int, int, str, str]]:
    """(title_id, star_id, code, cover_url) for rows with neither blob nor disk file."""
    conn = db._conn()
    try:
        rows = conn.execute(
            """
            SELECT t.id, t.star_id, t.code, COALESCE(t.cover_url, '')
            FROM titles t
            LEFT JOIN title_covers c ON c.title_id = t.id
            WHERE c.title_id IS NULL
            ORDER BY t.created_at DESC
            """
        ).fetchall()
    finally:
        conn.close()
    missing = [r for r in rows if not db._cover_on_disk(r[2])]
    return missing[:limit] if limit else missing


def _store(entries: list[tuple[int, int, str, str]], cover_map: dict[str, str]) -> int:
    """Write blob + dims, then export the disk variants. Returns rows stored."""
    stored = 0
    conn = db._conn()
    try:
        with conn.transaction():
            for title_id, _star_id, code, _url in entries:
                b64 = cover_map.get(code) or ""
                if not b64:
                    continue
                dims = db._cover_dims_from_b64(b64) or (0, 0)
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO title_covers (title_id, cover_data)
                        VALUES (%s, %s)
                        ON CONFLICT (title_id) DO UPDATE SET
                            cover_data = EXCLUDED.cover_data,
                            updated_at = now()
                        """,
                        (title_id, db.cover_bytes(b64)),
                    )
                    cur.execute(
                        "UPDATE titles SET cover_w = %s, cover_h = %s, updated_at = now()"
                        " WHERE id = %s",
                        (dims[0] or None, dims[1] or None, title_id),
                    )
                db.clear_blacklist_entries(conn, _star_id, [code])
                stored += 1
    finally:
        conn.close()

    for title_id, _star_id, code, _url in entries:
        b64 = cover_map.get(code) or ""
        if b64:
            db._write_cover_to_disk(code, b64)
    return stored


async def main() -> int:
    ap = argparse.ArgumentParser(description="Repair coverless titles")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    entries = _load_coverless(args.limit)
    print(f"coverless titles (no blob, no disk file): {len(entries)}")
    if not entries:
        return 0
    for _tid, _sid, code, url in entries[:10]:
        print(f"  {code:<12} {url[:70]}")
    if args.dry_run:
        return 0

    cover_map = await download_covers_batch(
        [(code, url) for _tid, _sid, code, url in entries],
        concurrency=args.concurrency,
    )
    print(f"downloaded {len(cover_map)}/{len(entries)} covers")
    stored = _store(entries, cover_map)
    print(f"stored {stored} cover blob(s) + exported disk variants")
    failed = [code for _t, _s, code, _u in entries if code not in cover_map]
    if failed:
        print(f"still coverless ({len(failed)}): {', '.join(failed[:12])}"
              + (" ..." if len(failed) > 12 else ""))
    print("restart xstream-backend (or wait 30 min) so /api/stars picks up the new URLs")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
