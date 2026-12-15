"""scripts/backfill_deleted_stars.py — Backfill deleted_stars from user_events + stars-router.log.

Idempotent: skips any (code, deleted_at) pair already present in deleted_stars.
"""

from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.db.connection import _conn
from core.db.schema import init_schema


# Example log line:
# star added: Foo Bar (ABCD-123) from https://ijavtorrent.com/actress/foo-bar-12345
ADD_LOG_RE = re.compile(
    r"star added:\s+(.+?)\s+\(([A-Za-z0-9_-]+)\)\s+from\s+(https?://\S+)"
)


def parse_stars_router_log(log_path: str) -> dict[str, tuple[str, str]]:
    """Return {code: (name, star_page_url)} parsed from stars-router.log."""
    mapping: dict[str, tuple[str, str]] = {}
    if not os.path.isfile(log_path):
        return mapping
    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = ADD_LOG_RE.search(line)
            if m:
                name, code, url = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
                mapping[code] = (name, url)
    return mapping


def find_cover_thumb(code: str) -> str | None:
    c_lower = code.lower()
    base_dir = os.path.join(ROOT, "images", "titles", c_lower)
    if os.path.isfile(os.path.join(base_dir, f"{c_lower}_thumb.webp")):
        return f"/images/titles/{c_lower}/{c_lower}_thumb.webp"
    if os.path.isfile(os.path.join(base_dir, f"{c_lower}_thumb.jpg")):
        return f"/images/titles/{c_lower}/{c_lower}_thumb.jpg"
    return None


def main() -> None:
    init_schema()
    log_map = parse_stars_router_log(os.path.join(ROOT, "logs", "stars-router.log"))

    conn = _conn()
    try:
        # Map add_star events for names/titles_found fallback
        add_rows = conn.execute(
            """
            SELECT code, meta
            FROM user_events
            WHERE event = 'add_star' AND code IS NOT NULL
            ORDER BY ts ASC
            """
        ).fetchall()
        add_meta: dict[str, dict] = {}
        for code, meta in add_rows:
            if isinstance(meta, dict):
                add_meta[code] = meta

        # Latest delete_star timestamp per distinct code
        del_rows = conn.execute(
            """
            SELECT code, MAX(ts) AS deleted_at
            FROM user_events
            WHERE event = 'delete_star' AND code IS NOT NULL
            GROUP BY code
            ORDER BY MAX(ts) DESC
            """
        ).fetchall()

        existing = {
            (r[0], r[1])
            for r in conn.execute("SELECT code, deleted_at FROM deleted_stars").fetchall()
        }

        inserted = 0
        with_url = 0
        for code, deleted_at in del_rows:
            if (code, deleted_at) in existing:
                continue
            log_info = log_map.get(code)
            meta = add_meta.get(code, {})
            name = (log_info[0] if log_info else "") or str(meta.get("name") or "") or code
            url = log_info[1] if log_info else ""
            if url:
                with_url += 1
            titles_count = int(meta.get("titles_found") or 0)
            cover_url = find_cover_thumb(code)

            conn.execute(
                """
                INSERT INTO deleted_stars
                    (code, name, jp, handle, star_page_url, titles_count, cover_url, deleted_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [code, name, name, "", url, titles_count, cover_url, deleted_at],
            )
            inserted += 1

        print(f"Backfill complete: inserted={inserted}, with_url={with_url}, total_delete_codes={len(del_rows)}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
