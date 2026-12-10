"""scripts/enforce_min1080.py — Enforce the >=1080p-only magnet policy on existing rows.

The sync sink now admits only >=1080p candidates (see
TitleSyncSink._meets_min / scrapers/v2/sinks.py). Rows synced before the
policy can still have a sub-1080p primary ([HD] / 720p / untagged) and/or
sub-1080p entries in all_magnets (checker swap fallbacks). This script
brings stored rows in line, offline — no refetch needed:

- primary sub-1080p with an eligible candidate in all_magnets
  -> swap primary to the best eligible entry (stored order is
     best-first), prune all_magnets to eligible entries, and clear the
     magnet check so the checker re-validates the new primary.
- primary sub-1080p without any eligible candidate
  -> delete the row and seal the code in title_blacklist
     (reason 'sub_1080p'), mirroring cleanup_bad_titles.py. The sink
     will re-reject the title as no_magnet on later syncs until a
     >=1080p release appears.
- primary already eligible -> prune sub-1080p all_magnets entries only.

Liked titles are never deleted. (At policy rollout every liked primary
was already [FHD]/[FHDC], so the swap/prune paths do not affect them
either.)

Usage:
    .venv/bin/python scripts/enforce_min1080.py           # dry-run report
    .venv/bin/python scripts/enforce_min1080.py --apply   # write (stop backend first)
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from psycopg.types.json import Jsonb

from core.db import _conn
from scrapers.v2.sinks import _extract_hash, magnet_is_hd_source, meets_min_resolution

IMAGES_DIR = Path("images/titles")


def _eligible(entry: dict) -> bool:
    return meets_min_resolution(
        str(entry.get("resolution") or ""),
        magnet_is_hd_source(str(entry.get("magnet") or "")),
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="actually write (stop the backend first)")
    args = ap.parse_args()

    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT id, star_id, code, resolution, magnet, magnet_hash,"
            " all_magnets, user_liked FROM titles"
        ).fetchall()

        swaps: list[tuple] = []   # (id, code, cand_entry, pruned_magnets)
        deletes: list[tuple] = []  # (id, star_id, code)
        prunes: list[tuple] = []   # (id, code, pruned_magnets)
        liked_kept = 0

        for _id, star_id, code, resolution, magnet, _hash, all_magnets, liked in rows:
            mags = all_magnets if isinstance(all_magnets, list) else []
            if isinstance(mags, str):
                try:
                    mags = json.loads(mags)
                except (TypeError, ValueError):
                    mags = []
            entries = [e for e in mags if isinstance(e, dict) and e.get("magnet")]
            eligible = [e for e in entries if _eligible(e)]
            primary_ok = meets_min_resolution(resolution or "", magnet_is_hd_source(magnet or ""))

            if primary_ok:
                if len(eligible) != len(entries):
                    prunes.append((_id, code, eligible))
                continue

            if eligible:
                swaps.append((_id, code, eligible[0], eligible))
            elif liked:
                liked_kept += 1
            else:
                deletes.append((_id, star_id, code))

        print(f"swap primary to >=1080p candidate: {len(swaps)}")
        for _id, code, cand, _ in swaps:
            print(f"    - {code} -> {cand.get('resolution') or '(curated)'} {_extract_hash(cand.get('magnet') or '')}")
        print(f"delete sub-1080p-only titles: {len(deletes)}")
        for _id, _star, code in deletes:
            print(f"    - {code}")
        print(f"prune sub-1080p candidates only: {len(prunes)}")
        for _id, code, _ in prunes[:20]:
            print(f"    - {code}")
        if len(prunes) > 20:
            print(f"    ... and {len(prunes) - 20} more")
        if liked_kept:
            print(f"liked sub-1080p titles kept: {liked_kept}")

        if not args.apply:
            print("dry-run: pass --apply to execute (stop xstream-backend first)")
            return

        with conn.transaction():
            for _id, _code, cand, pruned in swaps:
                conn.execute(
                    """
                    UPDATE titles
                    SET magnet = %s, magnet_hash = %s, resolution = %s,
                        all_magnets = %s, magnet_status = NULL,
                        magnet_checked_at = NULL, magnet_checked_hash = NULL,
                        dead_since = NULL, updated_at = now()
                    WHERE id = %s
                    """,
                    (
                        cand.get("magnet"),
                        _extract_hash(cand.get("magnet") or ""),
                        cand.get("resolution") or "",
                        Jsonb(pruned),
                        _id,
                    ),
                )
            for _id, _code, pruned in prunes:
                conn.execute(
                    "UPDATE titles SET all_magnets = %s, updated_at = now() WHERE id = %s",
                    (Jsonb(pruned), _id),
                )
            if deletes:
                placeholders = ", ".join(["%s"] * len(deletes))
                with conn.cursor() as cur:
                    cur.executemany(
                        """
                        INSERT INTO title_blacklist (star_id, code, reason)
                        VALUES (%s, %s, 'sub_1080p')
                        ON CONFLICT (star_id, code) DO UPDATE SET
                            reason = 'sub_1080p',
                            skip_count = title_blacklist.skip_count + 1,
                            last_seen = now()
                        """,
                        [(star_id, code) for _id, star_id, code in deletes],
                    )
                conn.execute(
                    f"DELETE FROM titles WHERE id IN ({placeholders})",
                    [d[0] for d in deletes],
                )

        covers_removed = 0
        for _id, _star, code in deletes:
            cover_dir = IMAGES_DIR / code.lower()
            if cover_dir.is_dir():
                shutil.rmtree(cover_dir, ignore_errors=True)
                covers_removed += 1
        print(
            f"applied: swapped={len(swaps)} pruned={len(prunes)} "
            f"deleted={len(deletes)} cover_dirs_removed={covers_removed}"
        )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
