"""core/db/comments.py — Persistence for per-title danmaku comments."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .connection import _conn


def _iso_utc(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    return str(val)


def add_comment(
    *,
    code: str,
    content: str,
    star_code: str | None = None,
    color: str | None = None,
) -> dict[str, Any]:
    """Insert a comment for a title and return the created record."""
    conn = _conn()
    try:
        row = conn.execute(
            """
            INSERT INTO title_comments (code, star_code, content, color)
            VALUES (%s, %s, %s, %s)
            RETURNING id, code, star_code, content, color, created_at
            """,
            [code.upper(), star_code.upper() if star_code else None, content, color],
        ).fetchone()
        return {
            "id": row[0],
            "code": row[1],
            "star_code": row[2],
            "content": row[3],
            "color": row[4],
            "created_at": _iso_utc(row[5]),
        }
    finally:
        conn.close()


def list_comments(code: str, limit: int = 80) -> list[dict[str, Any]]:
    """List recent comments for a single title code."""
    conn = _conn()
    try:
        rows = conn.execute(
            """
            SELECT id, code, star_code, content, color, created_at
            FROM title_comments
            WHERE code = %s
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            [code.upper(), max(1, min(int(limit), 200))],
        ).fetchall()
        return [
            {
                "id": r[0],
                "code": r[1],
                "star_code": r[2],
                "content": r[3],
                "color": r[4],
                "created_at": _iso_utc(r[5]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def list_comments_batch(codes: list[str], per_code: int = 30) -> dict[str, list[dict[str, Any]]]:
    """Fetch recent comments for multiple title codes in one query."""
    norm = [c.upper() for c in codes if c]
    if not norm:
        return {}
    conn = _conn()
    try:
        rows = conn.execute(
            """
            SELECT id, code, star_code, content, color, created_at
            FROM (
                SELECT id, code, star_code, content, color, created_at,
                       ROW_NUMBER() OVER (PARTITION BY code ORDER BY created_at DESC, id DESC) AS rn
                FROM title_comments
                WHERE code = ANY(%s)
            ) sub
            WHERE rn <= %s
            ORDER BY code, created_at ASC, id ASC
            """,
            [norm, max(1, min(int(per_code), 100))],
        ).fetchall()
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r[1], []).append({
                "id": r[0],
                "code": r[1],
                "star_code": r[2],
                "content": r[3],
                "color": r[4],
                "created_at": _iso_utc(r[5]),
            })
        return out
    finally:
        conn.close()


def delete_comment(comment_id: int) -> dict[str, Any] | None:
    """Delete a comment by id and return its code/id if it existed."""
    conn = _conn()
    try:
        row = conn.execute(
            "DELETE FROM title_comments WHERE id = %s RETURNING id, code",
            [comment_id],
        ).fetchone()
        if not row:
            return None
        return {"id": row[0], "code": row[1]}
    finally:
        conn.close()
