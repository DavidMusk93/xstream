from __future__ import annotations

import re
from typing import Any

from core.db.connection import _conn

_BTIH_RE = re.compile(r"xt=urn:btih:([a-f0-9]{40})", re.IGNORECASE)


def _extract_hash(magnet: str | None) -> str:
    if not magnet:
        return ""
    m = _BTIH_RE.search(magnet)
    return m.group(1).lower() if m else ""


def _parse_size_gb(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw or "").strip().lower()
    m = re.search(r"([\d.]+)\s*(gb|mb|tb)?", s)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2) or "gb"
    if unit == "tb":
        return val * 1024.0
    if unit == "mb":
        return val / 1024.0
    return val


def load_archive_states() -> dict[str, dict[str, Any]]:
    """Load persisted L3 archive state rows keyed by lowercase magnet_hash."""
    conn = _conn()
    try:
        rows = conn.execute(
            """
            SELECT magnet_hash, status, last_node, last_job_id, last_error,
                   retry_count, next_retry_at
            FROM archive_state
            """
        ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for h, status, node, jid, err, retries, next_retry in rows:
            if not h:
                continue
            out[str(h).strip().lower()] = {
                "status": str(status or "pending"),
                "last_node": node,
                "last_job_id": jid,
                "last_error": err,
                "retry_count": int(retries or 0),
                "next_retry_at": float(next_retry or 0.0),
            }
        return out
    finally:
        conn.close()


def upsert_archive_state(
    magnet_hash: str,
    status: str,
    *,
    last_node: str | None = None,
    last_job_id: str | None = None,
    last_error: str | None = None,
    retry_count: int = 0,
    next_retry_at: float = 0.0,
) -> None:
    """Persist an L3 archive state transition into PostgreSQL."""
    h = magnet_hash.strip().lower()
    if not h:
        return
    conn = _conn()
    try:
        conn.execute(
            """
            INSERT INTO archive_state (
                magnet_hash, status, last_node, last_job_id, last_error,
                retry_count, next_retry_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (magnet_hash) DO UPDATE SET
                status = EXCLUDED.status,
                last_node = COALESCE(EXCLUDED.last_node, archive_state.last_node),
                last_job_id = COALESCE(EXCLUDED.last_job_id, archive_state.last_job_id),
                last_error = EXCLUDED.last_error,
                retry_count = EXCLUDED.retry_count,
                next_retry_at = EXCLUDED.next_retry_at,
                updated_at = CURRENT_TIMESTAMP
            """,
            (h, status, last_node, last_job_id, last_error, int(retry_count), float(next_retry_at)),
        )
        conn.commit()
    finally:
        conn.close()


def swap_stalled_liked_magnet(stalled_hash: str) -> tuple[str, str, str] | None:
    """Swap a liked title whose magnet repeatedly stalled at 0B to an alternate HD magnet in all_magnets.

    Returns (code, new_hash, new_magnet) if swapped, else None. Only swaps to
    >=1080p candidates (minimum-resolution policy): explicit sub-1080p tags
    (720p/[HD]) never qualify regardless of file size, and untagged
    candidates qualify only from curated HD sources.
    """
    # Local import: scrapers.v2.sinks imports core.db, so a module-level
    # import here would be circular.
    from scrapers.v2.sinks import magnet_is_hd_source, meets_min_resolution
    h = stalled_hash.strip().lower()
    if not h:
        return None
    conn = _conn()
    try:
        row = conn.execute(
            """
            SELECT id, code, all_magnets
            FROM titles
            WHERE user_liked = 1 AND LOWER(magnet_hash) = %s
            LIMIT 1
            """,
            (h,),
        ).fetchone()
        if not row:
            return None
        title_id, code, all_magnets = row
        if not isinstance(all_magnets, list):
            return None

        # Avoid cycling back to hashes that already failed repeatedly in archive_state.
        bad_rows = conn.execute(
            "SELECT magnet_hash FROM archive_state WHERE retry_count >= 2 AND status = 'failed'"
        ).fetchall()
        bad_hashes = {str(r[0]).strip().lower() for r in bad_rows if r and r[0]}
        bad_hashes.add(h)

        for item in all_magnets:
            if not isinstance(item, dict):
                continue
            cand_mag = str(item.get("magnet") or item.get("url") or "").strip()
            cand_hash = _extract_hash(cand_mag)
            if not cand_hash or cand_hash in bad_hashes:
                continue
            res = str(item.get("resolution") or item.get("quality") or "").strip()
            if not meets_min_resolution(res, magnet_is_hd_source(cand_mag)):
                continue
            new_res = res or "[FHD]"
            conn.execute(
                """
                UPDATE titles
                SET magnet = %s,
                    magnet_hash = %s,
                    resolution = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (cand_mag, cand_hash, new_res, title_id),
            )
            conn.commit()
            return (str(code), cand_hash, cand_mag)
        return None
    finally:
        conn.close()


def delete_archive_states(hashes: list[str]) -> int:
    """Delete archive_state rows for the given magnet hashes."""
    norm = sorted({h.strip().lower() for h in hashes if h and h.strip()})
    if not norm:
        return 0
    conn = _conn()
    try:
        cur = conn.execute(
            "DELETE FROM archive_state WHERE LOWER(magnet_hash) = ANY(%s)",
            (norm,),
        )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def list_orphan_archive_states() -> list[tuple[str, str]]:
    """Return (magnet_hash, status) rows in archive_state no longer referenced by any title.

    Preserves failed-magnet rows that are still referenced inside an existing
    title's ``all_magnets`` list so auto-swap does not cycle back to them.
    """
    conn = _conn()
    try:
        rows = conn.execute(
            """
            SELECT LOWER(a.magnet_hash), COALESCE(a.status, 'pending')
            FROM archive_state a
            WHERE NOT EXISTS (
                SELECT 1
                FROM titles t
                WHERE LOWER(t.magnet_hash) = LOWER(a.magnet_hash)
                   OR (
                       a.status = 'failed'
                       AND t.all_magnets IS NOT NULL
                       AND t.all_magnets::text ILIKE '%' || a.magnet_hash || '%'
                   )
            )
            """
        ).fetchall()
        return [(str(h), str(st)) for h, st in rows if h]
    finally:
        conn.close()
