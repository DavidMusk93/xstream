"""core/db/deleted_stars.py — Persistence for deleted star replay & restore."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from psycopg.types.json import Jsonb

from .connection import _conn


def _iso_utc(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    return str(val)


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
    """Return deleted star history ordered newest-first."""
    conn = _conn()
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_restored:
            clauses.append("restored_at IS NULL")
        q = query.strip()
        if q:
            like = f"%{q}%"
            clauses.append("(name ILIKE %s OR jp ILIKE %s OR code ILIKE %s OR handle ILIKE %s)")
            params.extend([like, like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        rows = conn.execute(
            f"""
            SELECT id, code, name, jp, handle, star_page_url, profile,
                   titles_count, cover_url, deleted_at, restored_at
            FROM deleted_stars
            {where}
            ORDER BY deleted_at DESC, id DESC
            LIMIT %s
            """,
            params,
        ).fetchall()
        return [
            {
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
            }
            for r in rows
        ]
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
        }
    finally:
        conn.close()


def mark_deleted_star_restored(deleted_id: int) -> bool:
    """Mark a deleted_stars record as restored."""
    conn = _conn()
    try:
        cur = conn.execute(
            "UPDATE deleted_stars SET restored_at = CURRENT_TIMESTAMP WHERE id = %s",
            [deleted_id],
        )
        return cur.rowcount > 0
    finally:
        conn.close()


def purge_deleted_star_entry(deleted_id: int) -> bool:
    """Remove a history entry from deleted_stars."""
    conn = _conn()
    try:
        cur = conn.execute("DELETE FROM deleted_stars WHERE id = %s", [deleted_id])
        return cur.rowcount > 0
    finally:
        conn.close()
