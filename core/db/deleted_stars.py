"""core/db/deleted_stars.py — Persistence & actress deduplication for deleted star replay."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from psycopg.types.json import Jsonb

from scrapers.v2.extractors import normalize_actress_url

from .connection import _conn


def _iso_utc(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    return str(val)


def canonical_actress_key(star_page_url: str | None, name: str | None, code: str | None) -> str:
    """Stable identity for an actress across different representative title codes."""
    parsed = normalize_actress_url(star_page_url or "")
    if parsed:
        return f"id:{parsed[2]}"
    norm_name = (name or "").strip().lower()
    if norm_name:
        return f"name:{norm_name}"
    return f"code:{(code or '').strip().upper()}"


def _row_to_dict(r: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": r[0],
        "code": r[1],
        "name": r[2],
        "jp": r[3] or "",
        "handle": r[4] or "",
        "star_page_url": r[5] or "",
        "profile": r[6] if isinstance(r[6], dict) else None,
        "titles_count": int(r[7] or 0),
        "cover_url": r[8],
        "deleted_at": _iso_utc(r[9]),
        "restored_at": _iso_utc(r[10]),
        "delete_count": 1,
        # Codes of merged-away sibling rows (same actress, older deletions);
        # the router probes these for a locally exported cover and pops it.
        "sibling_codes": [],
    }


def record_deleted_star(
    *,
    code: str,
    name: str,
    jp: str = "",
    handle: str = "",
    star_page_url: str = "",
    profile: dict[str, Any] | None = None,
    titles_count: int = 0,
    cover_url: str | None = None,
    deleted_at: datetime | None = None,
) -> int:
    """Insert a snapshot of a deleted star and return its row id."""
    conn = _conn()
    try:
        prof = Jsonb(profile) if isinstance(profile, dict) and profile else None
        if deleted_at is not None:
            row = conn.execute(
                """
                INSERT INTO deleted_stars
                    (code, name, jp, handle, star_page_url, profile, titles_count, cover_url, deleted_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                [code, name, jp or "", handle or "", star_page_url or "", prof, int(titles_count or 0), cover_url, deleted_at],
            ).fetchone()
        else:
            row = conn.execute(
                """
                INSERT INTO deleted_stars
                    (code, name, jp, handle, star_page_url, profile, titles_count, cover_url)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                [code, name, jp or "", handle or "", star_page_url or "", prof, int(titles_count or 0), cover_url],
            ).fetchone()
        return int(row[0])
    finally:
        conn.close()


def list_deleted_stars(
    *,
    limit: int = 120,
    query: str = "",
    include_restored: bool = True,
) -> list[dict[str, Any]]:
    """Return deleted star history deduplicated & merged by actress identity, newest-first."""
    conn = _conn()
    try:
        rows = conn.execute(
            """
            SELECT id, code, name, jp, handle, star_page_url, profile,
                   titles_count, cover_url, deleted_at, restored_at
            FROM deleted_stars
            ORDER BY deleted_at DESC, id DESC
            """
        ).fetchall()

        merged: list[dict[str, Any]] = []
        by_key: dict[str, dict[str, Any]] = {}
        for r in rows:
            item = _row_to_dict(r)
            key = canonical_actress_key(item["star_page_url"], item["name"], item["code"])
            existing = by_key.get(key)
            if existing is None:
                by_key[key] = item
                merged.append(item)
            else:
                # Rows are ordered newest-first; keep newest id/code/deleted_at/restored_at,
                # and backfill any richer metadata from older records.
                existing["delete_count"] += 1
                existing["sibling_codes"].append(item["code"])
                if not existing["star_page_url"] and item["star_page_url"]:
                    existing["star_page_url"] = item["star_page_url"]
                if not existing["cover_url"] and item["cover_url"]:
                    existing["cover_url"] = item["cover_url"]
                if not existing["profile"] and item["profile"]:
                    existing["profile"] = item["profile"]
                if not existing["jp"] and item["jp"]:
                    existing["jp"] = item["jp"]
                if item["titles_count"] > existing["titles_count"]:
                    existing["titles_count"] = item["titles_count"]

        q = query.strip().lower()
        out: list[dict[str, Any]] = []
        cap = max(1, min(int(limit), 500))
        for item in merged:
            if not include_restored and item["restored_at"] is not None:
                continue
            if q and not (
                q in item["name"].lower()
                or q in item["jp"].lower()
                or q in item["code"].lower()
                or q in item["handle"].lower()
            ):
                continue
            out.append(item)
            if len(out) >= cap:
                break
        return out
    finally:
        conn.close()


def get_deleted_star(deleted_id: int) -> dict[str, Any] | None:
    """Fetch a single deleted_stars record by id."""
    conn = _conn()
    try:
        r = conn.execute(
            """
            SELECT id, code, name, jp, handle, star_page_url, profile,
                   titles_count, cover_url, deleted_at, restored_at
            FROM deleted_stars
            WHERE id = %s
            """,
            [deleted_id],
        ).fetchone()
        if not r:
            return None
        return _row_to_dict(r)
    finally:
        conn.close()


def _sibling_ids_for(conn, deleted_id: int) -> list[int]:
    """Return all deleted_stars row ids sharing the same canonical actress identity."""
    row = conn.execute(
        "SELECT code, name, star_page_url FROM deleted_stars WHERE id = %s",
        [deleted_id],
    ).fetchone()
    if not row:
        return []
    target_key = canonical_actress_key(row[2], row[1], row[0])
    all_rows = conn.execute("SELECT id, code, name, star_page_url FROM deleted_stars").fetchall()
    return [
        int(r[0])
        for r in all_rows
        if canonical_actress_key(r[3], r[2], r[1]) == target_key
    ]


def mark_deleted_star_restored(deleted_id: int) -> bool:
    """Mark a deleted_stars record (and any merged duplicates of the same actress) as restored."""
    conn = _conn()
    try:
        ids = _sibling_ids_for(conn, deleted_id)
        if not ids:
            return False
        cur = conn.execute(
            "UPDATE deleted_stars SET restored_at = CURRENT_TIMESTAMP WHERE id = ANY(%s)",
            [ids],
        )
        return cur.rowcount > 0
    finally:
        conn.close()


def purge_deleted_star_entry(deleted_id: int) -> bool:
    """Remove a history entry (and any merged duplicates of the same actress) from deleted_stars."""
    conn = _conn()
    try:
        ids = _sibling_ids_for(conn, deleted_id)
        if not ids:
            return False
        cur = conn.execute("DELETE FROM deleted_stars WHERE id = ANY(%s)", [ids])
        return cur.rowcount > 0
    finally:
        conn.close()
