"""core/db/crud.py — Basic CRUD operations

After wide-table simplification:
- The titles table inlines magnet info directly, no separate magnets table is maintained
- Cover blobs live in the title_covers table (1:1 with titles)
- Remove all magnets-related CRUD
"""

from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path

from PIL import Image
from psycopg.types.json import Jsonb

from core.logger import get_logger
from .connection import _conn
from .ops_log import trace_db

log = get_logger("db-crud")


SCRIPT_DIR = Path(__file__).resolve().parent.parent.parent
IMAGES_DIR = SCRIPT_DIR / "images" / "titles"
JPEG_QUALITY = 90


def _cover_dims_from_b64(b64_data: str | None) -> tuple[int, int] | None:
    """Decode base64 cover and return (width, height), or None."""
    if not b64_data:
        return None
    if b64_data.startswith("data:image/"):
        b64_data = b64_data.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64_data)
        with Image.open(io.BytesIO(raw)) as img:
            return img.width, img.height
    except Exception:
        return None


def cover_bytes(cover: str | bytes | None) -> bytes | None:
    """Raw image bytes from a base64 / data-URI string (pipeline form) or bytes.

    title_covers.cover_data stores these raw bytes (BYTEA).
    """
    if not cover:
        return None
    if isinstance(cover, (bytes, memoryview)):
        return bytes(cover)
    if cover.startswith("data:"):
        cover = cover.split(",", 1)[1]
    try:
        return base64.b64decode(cover)
    except Exception:
        return None


def _normalize_to_jpeg(cover: str | bytes | None) -> bytes | None:
    """Normalize a cover (base64 / data URI / raw bytes) to JPEG bytes."""
    raw = cover_bytes(cover)
    if not raw:
        return None
    try:
        img = Image.open(io.BytesIO(raw))
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
        return out.getvalue()
    except Exception:
        return None


def _safe_code(code: str) -> str:
    """Normalize and validate a title code for filesystem use."""
    if not code:
        raise ValueError("empty code")
    code_lower = code.lower()
    if not re.fullmatch(r"[a-z0-9_-]+", code_lower):
        raise ValueError(f"invalid code for filesystem: {code}")
    return code_lower


def _cover_on_disk(code: str) -> bool:
    """True when the exported full-size JPEG for this code exists on disk.

    Used by the sync sink to accept a row without a fresh blob: Caddy serves
    these files directly, so no /api/cover fallback is needed.
    """
    try:
        code_lower = _safe_code(code)
    except ValueError:
        return False
    path = IMAGES_DIR / code_lower / f"{code_lower}.jpg"
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


def _write_cover_to_disk(code: str, cover: str | bytes | None) -> None:
    """Persist a cover (base64 / data URI / raw bytes) to images/titles/{code}/{code}.jpg."""
    if not cover:
        return
    try:
        code_lower = _safe_code(code)
    except ValueError as exc:
        log.warning(f"cover write skipped: {exc}")
        return
    out_dir = IMAGES_DIR / code_lower
    out_path = out_dir / f"{code_lower}.jpg"
    if out_path.exists() and out_path.stat().st_size > 0:
        return
    jpeg_bytes = _normalize_to_jpeg(cover)
    if not jpeg_bytes:
        return
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(jpeg_bytes)
        _write_variants(code_lower, jpeg_bytes)
    except Exception:
        log.warning(f"cover write failed for {code}", exc_info=True)


THUMB_WIDTH = 400
THUMB_QUALITY = 82
MID_WIDTH = 800
MID_QUALITY = 85


def _write_variant(code_lower: str, img: Image.Image, width: int, quality: int, suffix: str) -> None:
    """Generate {code}{suffix}.jpg (width px wide) next to the full cover."""
    variant_path = IMAGES_DIR / code_lower / f"{code_lower}{suffix}.jpg"
    if variant_path.exists() and variant_path.stat().st_size > 0:
        return
    if img.width > width:
        height = round(img.height * width / img.width)
        img = img.resize((width, height), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=quality, optimize=True)
    variant_path.write_bytes(out.getvalue())


def _write_variants(code_lower: str, full_jpeg: bytes) -> None:
    """Generate the thumb (THUMB_WIDTH) and mid (MID_WIDTH) variants.

    List/grid views load the thumb, the hero loads the mid via srcset;
    skipping these on write leaves new titles decoding the full-size cover
    until the next manual export run.
    """
    img = Image.open(io.BytesIO(full_jpeg))
    if img.mode in ("RGBA", "P", "LA"):
        img = img.convert("RGB")
    _write_variant(code_lower, img, THUMB_WIDTH, THUMB_QUALITY, "_thumb")
    _write_variant(code_lower, img, MID_WIDTH, MID_QUALITY, "_mid")


def _extract_hash(magnet: str | None) -> str | None:
    if not magnet:
        return None
    m = re.search(r"xt=urn:btih:([a-f0-9]{40})", magnet, re.I)
    return m.group(1).lower() if m else None


def _managed_conn(conn=None):
    """Connection management helper.

    If an external connection is passed, returns (conn, False)—caller is not responsible for closing.
    If not passed, checks out a pooled connection and returns (conn, True)—caller must close it
    (close() returns the connection to the pool). Pool connections are autocommit, so no
    commit() is needed for single statements.
    """
    if conn is not None:
        return conn, False
    return _conn(), True


@trace_db
def upsert_star(name, jp_name=None, handle=None, code=None, type=None, note=None, conn=None):
    """Insert or update star info, returns id"""
    managed, should_close = _managed_conn(conn)
    try:
        row = managed.execute("SELECT id FROM stars WHERE name = %s", (name,)).fetchone()
        if row:
            managed.execute("""
                UPDATE stars SET
                    jp_name = %s,
                    handle = %s,
                    code = %s,
                    type = %s,
                    note = %s,
                    updated_at = now()
                WHERE id = %s
            """, (jp_name, handle, code, type, note, row[0]))
            result = row[0]
        else:
            row = managed.execute("""
                INSERT INTO stars (name, jp_name, handle, code, type, note)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (name, jp_name, handle, code, type, note)).fetchone()
            result = row[0]
        return result
    finally:
        if should_close:
            managed.close()


@trace_db
def upsert_stars(star_rows, conn=None):
    """Batch upsert stars in one statement, returns {code: id}.

    Same semantics as calling upsert_star per row (given fields overwrite,
    a repeated name keeps its last row); unchanged rows are not rewritten.
    """
    if not star_rows:
        return {}
    cols = ("name", "jp_name", "handle", "code", "type", "note")
    by_name = {row.get("name"): row for row in star_rows}
    placeholders = ", ".join(["(%s, %s, %s, %s, %s, %s)"] * len(by_name))
    params = [row.get(c) for row in by_name.values() for c in cols]
    managed, should_close = _managed_conn(conn)
    try:
        with managed.transaction():
            id_by_name = dict(
                (name, star_id) for star_id, name in managed.execute(
                    f"""
                    INSERT INTO stars (name, jp_name, handle, code, type, note)
                    VALUES {placeholders}
                    ON CONFLICT (name) DO UPDATE SET
                        jp_name = EXCLUDED.jp_name,
                        handle = EXCLUDED.handle,
                        code = EXCLUDED.code,
                        type = EXCLUDED.type,
                        note = EXCLUDED.note,
                        updated_at = now()
                    WHERE (stars.jp_name, stars.handle, stars.code, stars.type, stars.note)
                    IS DISTINCT FROM
                          (EXCLUDED.jp_name, EXCLUDED.handle, EXCLUDED.code,
                           EXCLUDED.type, EXCLUDED.note)
                    RETURNING id, name
                    """,
                    params,
                ).fetchall()
            )
            unreturned = [n for n in by_name if n not in id_by_name]
            if unreturned:
                id_by_name.update(
                    (name, star_id) for star_id, name in managed.execute(
                        "SELECT id, name FROM stars WHERE name = ANY(%s)", (unreturned,)
                    ).fetchall()
                )
        return {row["code"]: id_by_name[row.get("name")] for row in star_rows}
    finally:
        if should_close:
            managed.close()


@trace_db
def load_all_title_codes(conn=None) -> set[tuple[int, str]]:
    """Load all (star_id, code) into memory set at once for batch existence checks"""
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute("SELECT star_id, code FROM titles").fetchall()
        return set(rows)
    finally:
        if should_close:
            managed.close()


# "Has an HD source" is decided by the >=1080p minimum-resolution policy
# (scrapers.v2.sinks.meets_min_resolution): [4K]/[8KVR]/[4KVR]/1080p tags
# and curated HD-source uploads count, makers hhd800 never covers
# (FALENO/DAHLIA max out at 4K uploads, VR tops at 8KVR) must not be
# re-backfilled forever.


def _parse_json_column(value):
    """Normalize a JSON/JSONB column value: psycopg3 returns parsed objects
    for JSONB, while older call sites/tests may still hand us a raw string."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


@trace_db
def load_title_codes_missing_metadata(conn=None) -> set[tuple[int, str]]:
    """Load (star_id, code) for titles missing critical metadata fields.

    Also flags titles whose magnet candidates contain no HD-resolution
    source (e.g. synced from the narrow RSS window during the 2026-08
    ijavtorrent outage, before the hhd800 upload rotated out) — the hybrid
    sync backfills their magnets when a source lists them again.
    """
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            """
            SELECT star_id, code FROM titles
            WHERE title IS NULL OR title = ''
               OR release_date IS NULL OR release_date = ''
               OR star_code IS NULL OR star_code = ''
               OR star_name IS NULL OR star_name = ''
               OR magnet IS NULL OR magnet = ''
               OR magnet_status = 'dead'
            """
        ).fetchall()
        result = set(rows)

        magnet_rows = managed.execute(
            "SELECT star_id, code, all_magnets FROM titles WHERE all_magnets IS NOT NULL"
        ).fetchall()
        # Local import: scrapers.v2.sinks imports core.db (circular at module level).
        from scrapers.v2.sinks import magnet_is_hd_source, meets_min_resolution

        for star_id, code, all_magnets in magnet_rows:
            mags = _parse_json_column(all_magnets)
            if not isinstance(mags, list):
                continue
            if not any(
                isinstance(m, dict)
                and meets_min_resolution(
                    str(m.get("resolution") or ""),
                    magnet_is_hd_source(str(m.get("magnet") or "")),
                )
                for m in mags
            ):
                result.add((star_id, code))
        return result
    finally:
        if should_close:
            managed.close()


@trace_db
def load_title_codes_missing_cover(conn=None) -> set[tuple[int, str]]:
    """Load (star_id, code) for titles with no usable cover.

    Uses cover_w IS NULL as a cheap proxy — cover blobs live in the separate
    title_covers table and are never scanned here.
    """
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            "SELECT star_id, code FROM titles WHERE cover_w IS NULL"
        ).fetchall()
        return set(rows)
    finally:
        if should_close:
            managed.close()


@trace_db
def load_blacklisted_codes(
    retry_days: int = 7,
    dead_retry_days: int = 30,
    cover_retry_hours: int = 12,
    conn=None,
) -> set[tuple[int, str]]:
    """Load (star_id, code) pairs currently on the title blacklist.

    Entries older than ``retry_days`` are not returned: they get one retry
    pass in the next sync (the source may have fixed the cover/magnet), and
    if they are still rejected the sink re-records them and ``last_seen``
    refreshes, blacklisting them for another window.

    Reasons with their own window:

    - ``dead_magnet`` (purged after a full liveness TTL): a swarm gone for a
      week is rarely back the next one — retry after ``dead_retry_days``.
    - ``no_cover`` / ``bad_cover``: the cover fetch failed (CDN hiccup,
      rate limit) or the source only served a vertical front cover. A 7-day
      exclusion meant one transient failure hid a fresh, playable release for
      a week (2026-12-13: NAAC-015 / MBRBN-054 had a live cover + [FHD]
      magnet and stayed blacklisted as ``no_cover``), so covers retry after
      ``cover_retry_hours``. Genuinely coverless titles simply re-fail and
      refresh ``last_seen``; the cost is one cover attempt per window.
    - ``other_star`` (the work belongs to a different actress): the
      attribution never changes, so the entry is permanent. Re-adding the
      row would only make the next sync download its cover and drop it again.
    """
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            """
            SELECT star_id, code FROM title_blacklist
            WHERE reason = 'other_star'
               OR (reason = 'dead_magnet'
                   AND last_seen > now() - make_interval(days => %s))
               OR (reason IN ('no_cover', 'bad_cover')
                   AND last_seen > now() - make_interval(hours => %s))
               OR (reason NOT IN ('dead_magnet', 'other_star', 'no_cover', 'bad_cover')
                   AND last_seen > now() - make_interval(days => %s))
            """,
            (dead_retry_days, cover_retry_hours, retry_days),
        ).fetchall()
        return set(rows)
    finally:
        if should_close:
            managed.close()


def record_blacklist_skips(
    conn, star_id: int, skips: list[tuple[str, str]]
) -> None:
    """Upsert (code, reason) skip records into title_blacklist.

    Meant to be called inside the caller's transaction (no autocommit
    concerns here). Repeated skips bump skip_count and refresh last_seen.
    """
    if not skips:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO title_blacklist (star_id, code, reason)
            VALUES (%s, %s, %s)
            ON CONFLICT (star_id, code) DO UPDATE SET
                reason = EXCLUDED.reason,
                skip_count = title_blacklist.skip_count + 1,
                last_seen = now()
            """,
            [(star_id, code, reason) for code, reason in skips],
        )


def clear_blacklist_entries(conn, star_id: int, codes: list[str]) -> None:
    """Remove codes from title_blacklist after they were written successfully
    (a retry-window pass that finally produced a usable cover + magnet)."""
    if not codes:
        return
    conn.execute(
        "DELETE FROM title_blacklist WHERE star_id = %s AND code = ANY(%s)",
        (star_id, codes),
    )


@trace_db
def load_rss_suppressed_stars(
    threshold: int = 3, cooldown_days: int = 7, conn=None
) -> set[int]:
    """Star IDs whose sukebei RSS supplement is temporarily suppressed.

    A star lands here after ``threshold`` consecutive syncs with zero usable
    RSS items (obscure names sukebei simply doesn't have). Querying them
    every sync just burns rate-limiter slots and spams the error log, so
    phase B skips them for ``cooldown_days``, then retries once.
    """
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            "SELECT star_id FROM star_rss_state"
            " WHERE empty_streak >= %s"
            " AND last_empty_at > now() - make_interval(days => %s)",
            (threshold, cooldown_days),
        ).fetchall()
        return {r[0] for r in rows}
    finally:
        if should_close:
            managed.close()


def record_rss_empty(star_id: int, conn=None) -> None:
    """Bump a star's consecutive empty-RSS streak."""
    managed, should_close = _managed_conn(conn)
    try:
        managed.execute(
            """
            INSERT INTO star_rss_state (star_id) VALUES (%s)
            ON CONFLICT (star_id) DO UPDATE SET
                empty_streak = star_rss_state.empty_streak + 1,
                last_empty_at = now()
            """,
            (star_id,),
        )
    finally:
        if should_close:
            managed.close()


def clear_rss_empty(star_id: int, conn=None) -> None:
    """Reset a star's empty-RSS streak after a sync found usable items."""
    managed, should_close = _managed_conn(conn)
    try:
        managed.execute("DELETE FROM star_rss_state WHERE star_id = %s", (star_id,))
    finally:
        if should_close:
            managed.close()


@trace_db
def delete_star_by_code(code: str, conn=None) -> bool:
    """Delete an actor and all associated data (titles, social_posts).

    Returns whether the actor was found and deleted.
    """
    managed, should_close = _managed_conn(conn)
    try:
        row = managed.execute("SELECT id FROM stars WHERE code = %s", (code,)).fetchone()
        if not row:
            return False
        star_id = row[0]

        # Delete in foreign-key dependency order: social_posts → titles → stars
        # (title_covers rows cascade with their titles). Pool connections are
        # autocommit: one transaction so a failure never leaves a half-deleted star.
        with managed.transaction():
            managed.execute("DELETE FROM social_posts WHERE star_id = %s", (star_id,))
            managed.execute("DELETE FROM titles WHERE star_id = %s", (star_id,))
            managed.execute("DELETE FROM stars WHERE id = %s", (star_id,))
        return True
    finally:
        if should_close:
            managed.close()


# ── X binding (injected posts) ──────────────────────────────────────

X_MAX_POSTS = 5
CREATOR_MAX_POSTS = 10


@trace_db
def find_star(key: str, conn=None) -> tuple[int, str, str] | None:
    """Resolve a star by code, name, jp name or ijav handle -> (id, code, name)."""
    managed, should_close = _managed_conn(conn)
    try:
        return managed.execute(
            """
            SELECT id, code, name FROM stars
            WHERE lower(code) = lower(%s) OR lower(name) = lower(%s)
               OR lower(jp_name) = lower(%s) OR lower(handle) = lower(%s)
            ORDER BY (lower(code) = lower(%s)) DESC, id
            LIMIT 1
            """,
            (key, key, key, key, key),
        ).fetchone()
    finally:
        if should_close:
            managed.close()


@trace_db
def save_x_profile(
    star_id: int,
    handle: str | None,
    name: str | None,
    avatar: str | None,
    posts: list[dict],
    not_found: bool = False,
    conn=None,
) -> dict:
    """Merge an injected X profile into a star; returns the stored profile.

    Posts merge with the stored ones by post id (an inject of 2 new posts
    never drops the other 3) and only the newest X_MAX_POSTS are kept. A
    different handle replaces the account and its posts; not_found clears
    everything but stamps x_checked_at so agents can skip the star.
    """
    managed, should_close = _managed_conn(conn)
    try:
        with managed.transaction():
            row = managed.execute(
                "SELECT x_handle, x_name, x_avatar FROM stars WHERE id = %s FOR UPDATE",
                (star_id,),
            ).fetchone()
            if row is None:
                raise LookupError(f"star {star_id} not found")
            old_handle, old_name, old_avatar = row

            if not_found:
                managed.execute(
                    "UPDATE stars SET x_handle = NULL, x_name = NULL, x_avatar = NULL,"
                    " x_checked_at = timezone('UTC', now()) WHERE id = %s",
                    (star_id,),
                )
                managed.execute(
                    "DELETE FROM social_posts WHERE star_id = %s AND platform = 'x'", (star_id,)
                )
                return {"handle": None, "posts": []}

            switched = bool(old_handle and handle and old_handle.lower() != handle.lower())
            handle = handle or old_handle
            if not switched:
                name = name or old_name
                avatar = avatar or old_avatar

            merged: dict[str, dict] = {}
            if not switched:
                for post_id, content, url, posted_at, media, meta in managed.execute(
                    "SELECT post_id, content, post_url, posted_at, media, meta FROM social_posts"
                    " WHERE star_id = %s AND platform = 'x'",
                    (star_id,),
                ).fetchall():
                    meta = meta or {}
                    merged[post_id or content] = {
                        "id": post_id, "text": content, "url": url, "posted_at": posted_at,
                        "media": media or [], "stats": meta.get("stats") or {},
                        "pinned": bool(meta.get("pinned")), "author": meta.get("author"),
                        "en": meta.get("en"),
                    }
            for p in posts:
                old = merged.get(p["id"])
                if not p["text"] and not p["media"]:
                    # Translation patch: only `en` changes on a stored post.
                    if old and p.get("en"):
                        merged[p["id"]] = {**old, "en": p["en"]}
                    continue
                if old and not p.get("en") and old.get("en") and old["text"] == p["text"]:
                    p = {**p, "en": old["en"]}
                merged[p["id"]] = p

            by_content: dict[str, dict] = {}
            for p in sorted(merged.values(), key=lambda p: p["posted_at"] is None):
                by_content.setdefault(p["text"], p)
            kept = sorted(
                by_content.values(),
                key=lambda p: (
                    p["posted_at"] is not None,
                    p["posted_at"] or 0,
                    int(p["id"]) if p["id"] and p["id"].isdigit() else 0,
                ),
                reverse=True,
            )[:X_MAX_POSTS]

            managed.execute(
                "UPDATE stars SET x_handle = %s, x_name = %s, x_avatar = %s, x_checked_at = timezone('UTC', now())"
                " WHERE id = %s",
                (handle, name, avatar, star_id),
            )
            managed.execute(
                "DELETE FROM social_posts WHERE star_id = %s AND platform = 'x'", (star_id,)
            )
            if kept:
                managed.cursor().executemany(
                    """
                    INSERT INTO social_posts
                        (star_id, platform, post_id, content, post_url, posted_at, media, meta)
                    VALUES (%s, 'x', %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            star_id, p["id"], p["text"], p["url"], p["posted_at"],
                            Jsonb(p["media"]),
                            Jsonb({
                                "stats": p["stats"], "pinned": p["pinned"],
                                "author": p["author"], "en": p.get("en"),
                            }),
                        )
                        for p in kept
                    ],
                )
            return {"handle": handle, "posts": kept}
    finally:
        if should_close:
            managed.close()


def _iso_utc(dt) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


@trace_db
def load_x_profiles(conn=None) -> dict[str, dict]:
    """{star code: profile} for every star an inject has touched."""
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            """
            SELECT s.code, s.x_handle, s.x_name, s.x_avatar, s.x_checked_at,
                   p.post_id, p.content, p.post_url, p.posted_at, p.media, p.meta
            FROM stars s
            LEFT JOIN social_posts p ON p.star_id = s.id AND p.platform = 'x'
            WHERE s.x_checked_at IS NOT NULL
            ORDER BY s.code, p.posted_at DESC NULLS LAST,
                     length(p.post_id) DESC, p.post_id DESC
            """
        ).fetchall()
    finally:
        if should_close:
            managed.close()
    out: dict[str, dict] = {}
    for code, handle, name, avatar, checked_at, post_id, content, url, posted_at, media, meta in rows:
        prof = out.setdefault(code, {
            "handle": handle,
            "name": name or "",
            "avatar": avatar or "",
            "checked_at": _iso_utc(checked_at),
            "posts": [],
        })
        if content is None:
            continue
        meta = meta or {}
        prof["posts"].append({
            "id": post_id or "",
            "text": content,
            "url": url or "",
            "posted_at": _iso_utc(posted_at),
            "media": media or [],
            "stats": meta.get("stats") or {},
            "pinned": bool(meta.get("pinned")),
            "author": meta.get("author") or "",
            "en": meta.get("en") or "",
        })
    return out


@trace_db
def list_x_status(conn=None) -> list[tuple]:
    """(code, name, jp_name, x_handle, x_checked_at, post_count) for every star."""
    managed, should_close = _managed_conn(conn)
    try:
        return managed.execute(
            """
            SELECT s.code, s.name, s.jp_name, s.x_handle, s.x_checked_at,
                   (SELECT count(*) FROM social_posts p WHERE p.star_id = s.id AND p.platform = 'x')
            FROM stars s
            ORDER BY s.x_checked_at NULLS FIRST, s.name
            """
        ).fetchall()
    finally:
        if should_close:
            managed.close()


# ── Body creators (accounts the owner follows, not library stars) ───

def _merge_creator_posts(stored: list[dict], incoming: list[dict]) -> list[dict]:
    """Merge injected posts into the stored ones by post id, newest 10 kept.

    A stored post survives an inject that omits it (an agent may only send
    the newest page), and an ``{url, en}``-only entry is a translation
    patch for a stored post (see docs/design/x-inject.md).
    """
    merged = {p["id"]: p for p in stored if p.get("id")}
    for p in incoming:
        old = merged.get(p["id"])
        if not p.get("text") and not p.get("media"):
            if old and p.get("en"):
                merged[p["id"]] = {**old, "en": p["en"]}
            continue
        if old and not p.get("en") and old.get("en") and old.get("text") == p.get("text"):
            p = {**p, "en": old["en"]}
        merged[p["id"]] = p
    by_content: dict[str, dict] = {}
    for p in sorted(merged.values(), key=lambda p: p.get("posted_at") is None):
        by_content.setdefault(p.get("text") or p["id"], p)
    return sorted(
        by_content.values(),
        key=lambda p: (
            p.get("posted_at") is not None,
            p.get("posted_at") or 0,
            int(p["id"]) if str(p.get("id") or "").isdigit() else 0,
        ),
        reverse=True,
    )[:CREATOR_MAX_POSTS]


@trace_db
def save_creator_profile(
    handle: str | None,
    name: str | None,
    avatar: str | None,
    posts: list[dict],
    not_found: bool = False,
    conn=None,
) -> dict:
    """Upsert one body creator by handle and merge its posts.

    ``handle`` is the identity (there is no star row). ``not_found`` with a
    handle only stamps ``checked_at`` — the creator and its posts stay, so a
    transient agent failure never empties the feed; a payload without any
    handle cannot create a row.
    """
    managed, should_close = _managed_conn(conn)
    try:
        clean = (handle or "").strip().lstrip("@")
        if not clean:
            raise LookupError("creator handle required")
        with managed.transaction():
            row = managed.execute(
                "SELECT id, name, avatar FROM body_creators"
                " WHERE lower(handle) = lower(%s) FOR UPDATE",
                (clean,),
            ).fetchone()
            if row is None:
                if not_found:
                    # A creator that was never injected has nothing to stamp:
                    # creators only exist because the owner follows them.
                    return {"handle": clean, "posts": []}
                creator_id = managed.execute(
                    "INSERT INTO body_creators (handle, name, avatar, checked_at)"
                    " VALUES (%s, %s, %s, timezone('UTC', now())) RETURNING id",
                    (clean, name, avatar),
                ).fetchone()[0]
                stored_posts: list[dict] = []
            else:
                creator_id, old_name, old_avatar = row
                stored_posts = [
                    {
                        "id": pid or content, "text": content, "url": url,
                        "posted_at": posted_at, "media": media or [],
                        "stats": (meta or {}).get("stats") or {},
                        "pinned": bool((meta or {}).get("pinned")),
                        "author": (meta or {}).get("author"),
                        "en": (meta or {}).get("en"),
                    }
                    for pid, content, url, posted_at, media, meta in managed.execute(
                        "SELECT post_id, content, post_url, posted_at, media, meta"
                        " FROM creator_posts WHERE creator_id = %s",
                        (creator_id,),
                    ).fetchall()
                ]
                if not not_found:
                    managed.execute(
                        "UPDATE body_creators SET name = %s, avatar = %s,"
                        " checked_at = timezone('UTC', now()), updated_at = now()"
                        " WHERE id = %s",
                        (name or old_name, avatar or old_avatar, creator_id),
                    )
            if not_found:
                managed.execute(
                    "UPDATE body_creators SET checked_at = timezone('UTC', now()),"
                    " updated_at = now() WHERE id = %s",
                    (creator_id,),
                )
                stored_posts.sort(
                    key=lambda p: (
                        p["posted_at"] is not None, p["posted_at"] or 0,
                        int(p["id"]) if str(p["id"]).isdigit() else 0,
                    ),
                    reverse=True,
                )
                return {"handle": clean, "posts": stored_posts[:CREATOR_MAX_POSTS]}

            kept = _merge_creator_posts(stored_posts, posts)
            managed.execute("DELETE FROM creator_posts WHERE creator_id = %s", (creator_id,))
            if kept:
                managed.cursor().executemany(
                    """
                    INSERT INTO creator_posts
                        (creator_id, post_id, content, post_url, posted_at, media, meta)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            creator_id, p["id"], p.get("text") or "", p.get("url"),
                            p.get("posted_at"), Jsonb(p.get("media") or []),
                            Jsonb({
                                "stats": p.get("stats") or {}, "pinned": bool(p.get("pinned")),
                                "author": p.get("author"), "en": p.get("en"),
                            }),
                        )
                        for p in kept
                    ],
                )
            return {"handle": clean, "posts": kept}
    finally:
        if should_close:
            managed.close()


@trace_db
def load_creators(conn=None) -> list[dict]:
    """Body creators with their posts, newest first — the /api/stars feed."""
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            """
            SELECT c.id, c.handle, c.name, c.avatar, c.checked_at,
                   p.post_id, p.content, p.post_url, p.posted_at, p.media, p.meta
            FROM body_creators c
            LEFT JOIN creator_posts p ON p.creator_id = c.id
            ORDER BY lower(c.handle), p.posted_at DESC NULLS LAST,
                     length(p.post_id) DESC, p.post_id DESC
            """
        ).fetchall()
    finally:
        if should_close:
            managed.close()
    out: dict[int, dict] = {}
    for cid, handle, name, avatar, checked_at, post_id, content, url, posted_at, media, meta in rows:
        creator = out.setdefault(cid, {
            "handle": handle,
            "name": name or "",
            "avatar": avatar or "",
            "checked_at": _iso_utc(checked_at),
            "posts": [],
        })
        if content is None:
            continue
        meta = meta or {}
        creator["posts"].append({
            "id": post_id or "",
            "text": content,
            "url": url or "",
            "posted_at": _iso_utc(posted_at),
            "media": media or [],
            "stats": meta.get("stats") or {},
            "pinned": bool(meta.get("pinned")),
            "author": meta.get("author") or "",
            "en": meta.get("en") or "",
        })
    return list(out.values())


@trace_db
def delete_creator(handle: str, conn=None) -> bool:
    """Remove a body creator and its posts; False when the handle is unknown."""
    managed, should_close = _managed_conn(conn)
    try:
        row = managed.execute(
            "DELETE FROM body_creators WHERE lower(handle) = lower(%s) RETURNING id",
            (handle.lstrip("@"),),
        ).fetchone()
        return row is not None
    finally:
        if should_close:
            managed.close()


# ── Sync run history ────────────────────────────────────────────────

@trace_db
def insert_sync_run(trigger: str, conn=None) -> int:
    """Start a sync run record, returns its id."""
    managed, should_close = _managed_conn(conn)
    try:
        row = managed.execute(
            "INSERT INTO sync_runs (trigger) VALUES (%s) RETURNING id", (trigger,)
        ).fetchone()
        return row[0]
    finally:
        if should_close:
            managed.close()


@trace_db
def finish_sync_run(
    run_id: int,
    status: str,
    total_new: int = 0,
    total_updated: int = 0,
    failed_count: int = 0,
    error: str | None = None,
    conn=None,
) -> None:
    """Mark a sync run finished/failed with its outcome."""
    managed, should_close = _managed_conn(conn)
    try:
        managed.execute(
            """
            UPDATE sync_runs SET
                status = %s, finished_at = now(), total_new = %s,
                total_updated = %s, failed_count = %s, error = %s
            WHERE id = %s
            """,
            (status, total_new, total_updated, failed_count, error, run_id),
        )
    finally:
        if should_close:
            managed.close()


@trace_db
def list_sync_runs(limit: int = 10, conn=None) -> list[dict]:
    """Recent sync runs, newest first. Timestamps are real datetime objects."""
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            """
            SELECT id, trigger, status, started_at, finished_at,
                   total_new, total_updated, failed_count, error
            FROM sync_runs ORDER BY id DESC LIMIT %s
            """,
            (limit,),
        ).fetchall()
        return [
            {
                "id": r[0], "trigger": r[1], "status": r[2],
                "started_at": r[3], "finished_at": r[4],
                "total_new": r[5], "total_updated": r[6],
                "failed_count": r[7], "error": r[8],
            }
            for r in rows
        ]
    finally:
        if should_close:
            managed.close()


# ── User behavior events (埋点) ─────────────────────────────────────

@trace_db
def insert_user_events(events: list[dict], conn=None) -> int:
    """Batch insert user behavior events. Returns inserted count."""
    if not events:
        return 0
    managed, should_close = _managed_conn(conn)
    try:
        with managed.cursor() as cur:
            cur.executemany(
                "INSERT INTO user_events (event, code, star_code, meta) VALUES (%s, %s, %s, %s)",
                [
                    (
                        str(e.get("event", ""))[:64],
                        (e.get("code") or None),
                        (e.get("star_code") or None),
                        Jsonb(e.get("meta")) if e.get("meta") is not None else None,
                    )
                    for e in events[:100]
                ],
            )
        return min(len(events), 100)
    finally:
        if should_close:
            managed.close()


# ── Magnet liveness check ───────────────────────────────────────────

# Post-sync checks run every 6h; without a backoff the same permanently dead
# magnets were re-probed each run (2-6 revivals out of ~30, 150-570s/run).
DEAD_RECHECK_INTERVAL = "3 days"
# Swarms die after an initial ok; re-probe primaries on this cadence so the UI
# does not keep serving magnets that passed a one-time September sweep.
OK_RECHECK_DAYS = 30
OK_RECHECK_INTERVAL = f"{OK_RECHECK_DAYS} days"

@trace_db
def load_title_for_magnet_check(code: str, conn=None) -> dict | None:
    """One title row for a targeted recheck (play_timeout feedback loop)."""
    managed, should_close = _managed_conn(conn)
    try:
        row = managed.execute(
            """
            SELECT id, code, magnet, magnet_hash, all_magnets,
                   magnet_status, magnet_checked_at
            FROM titles
            WHERE lower(code) = lower(%s)
              AND magnet IS NOT NULL AND magnet != ''
            LIMIT 1
            """,
            (code.strip(),),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "code": row[1],
            "magnet": row[2],
            "magnet_hash": row[3],
            "all_magnets": row[4],
            "magnet_status": row[5],
            "magnet_checked_at": row[6],
        }
    finally:
        if should_close:
            managed.close()


@trace_db
def load_title_magnet_by_code(code: str, conn=None) -> dict | None:
    """Return ``{code, magnet}`` for one title (on-demand full magnet fetch).

    ``/api/stars`` ships only the info-hash per title; the copy-magnet action
    asks for the full URI here.
    """
    managed, should_close = _managed_conn(conn)
    try:
        row = managed.execute(
            """
            SELECT code, magnet FROM titles
            WHERE lower(code) = lower(%s) AND magnet IS NOT NULL AND magnet <> ''
            LIMIT 1
            """,
            (code.strip(),),
        ).fetchone()
        return {"code": row[0], "magnet": row[1]} if row else None
    finally:
        if should_close:
            managed.close()


@trace_db
def load_titles_for_magnet_check(scope: str = "changed", conn=None) -> list[dict]:
    """Load titles whose primary magnet needs a liveness check.

    scope:
      - unchecked: never checked, or primary hash changed since the last check
      - dead:      currently marked dead (retry)
      - all:       every title with a magnet (full historical sweep)
      - changed:   unchecked OR dead not rechecked for DEAD_RECHECK_INTERVAL
                   OR ok but not rechecked for OK_RECHECK_INTERVAL
                   (post-sync default; a new primary hash is caught by unchecked)
    """
    where = "magnet IS NOT NULL AND magnet != ''"
    hash_changed = "magnet_hash IS DISTINCT FROM magnet_checked_hash"
    if scope == "unchecked":
        where += f" AND (magnet_checked_at IS NULL OR {hash_changed})"
    elif scope == "dead":
        where += " AND magnet_status = 'dead'"
    elif scope == "changed":
        where += (
            f" AND (magnet_checked_at IS NULL OR {hash_changed}"
            f" OR (magnet_status = 'dead'"
            f" AND magnet_checked_at < now() - interval '{DEAD_RECHECK_INTERVAL}')"
            f" OR (magnet_status = 'ok'"
            f" AND magnet_checked_at < now() - interval '{OK_RECHECK_INTERVAL}'))"
        )
    elif scope != "all":
        raise ValueError(f"unknown magnet check scope: {scope}")

    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            f"""
            SELECT id, code, magnet, magnet_hash, all_magnets,
                   magnet_status, magnet_checked_at
            FROM titles WHERE {where}
            """
        ).fetchall()
        return [
            {
                "id": r[0],
                "code": r[1],
                "magnet": r[2],
                "magnet_hash": r[3],
                "all_magnets": r[4],
                "magnet_status": r[5],
                "magnet_checked_at": r[6],
            }
            for r in rows
        ]
    finally:
        if should_close:
            managed.close()


@trace_db
def update_magnet_check_ok(title_id: int, checked_hash: str, conn=None) -> None:
    """Mark a title's primary magnet alive (clears any pending TTL purge)."""
    managed, should_close = _managed_conn(conn)
    try:
        managed.execute(
            """
            UPDATE titles SET magnet_status = 'ok', magnet_checked_at = now(),
                magnet_checked_hash = %s, dead_since = NULL, updated_at = now()
            WHERE id = %s
            """,
            (checked_hash, title_id),
        )
    finally:
        if should_close:
            managed.close()


@trace_db
def update_magnet_check_dead(title_id: int, checked_hash: str | None, conn=None) -> None:
    """Mark a title's primary magnet dead (no live candidate found).

    ``dead_since`` keeps the FIRST time the title was found dead: it drives
    the TTL purge (a dead title is retired only after DEAD_PURGE_TTL_DAYS,
    giving the swarm time to come back), so a repeated check must not
    restart the clock.
    """
    managed, should_close = _managed_conn(conn)
    try:
        managed.execute(
            """
            UPDATE titles SET magnet_status = 'dead', magnet_checked_at = now(),
                magnet_checked_hash = %s, dead_since = COALESCE(dead_since, now()),
                updated_at = now()
            WHERE id = %s
            """,
            (checked_hash, title_id),
        )
    finally:
        if should_close:
            managed.close()


@trace_db
def swap_primary_magnet(title_id: int, new_magnet: str, new_hash: str, conn=None) -> None:
    """Promote a live candidate from all_magnets to the primary magnet."""
    managed, should_close = _managed_conn(conn)
    try:
        managed.execute(
            """
            UPDATE titles SET magnet = %s, magnet_hash = %s,
                magnet_status = 'ok', magnet_checked_at = now(),
                magnet_checked_hash = %s, dead_since = NULL, updated_at = now()
            WHERE id = %s
            """,
            (new_magnet, new_hash, new_hash, title_id),
        )
    finally:
        if should_close:
            managed.close()


# A dead title stays on the TTL clock this long before it is retired: one
# full re-check window (3 days) plus slack, so a temporarily starved swarm
# can still come back. See docs/design/magnet-check.md.
DEAD_PURGE_TTL_DAYS = 7


@trace_db
def list_unplayable_titles(
    ttl_days: int | None = None, conn=None
) -> list[dict]:
    """Titles that can never play: dead-checked magnets or no magnet at all.

    ``ttl_days`` restricts the result to rows that have been unplayable for
    at least that long (dead since ``dead_since``; no-magnet rows since
    ``created_at``). Without it every unplayable row is returned.
    """
    where = "(magnet_status = 'dead' OR magnet IS NULL OR magnet = '')"
    params: tuple = ()
    if ttl_days is not None:
        where += (
            " AND (CASE WHEN magnet_status = 'dead'"
            " THEN COALESCE(dead_since, magnet_checked_at, created_at)"
            " ELSE created_at END) < now() - make_interval(days => %s)"
        )
        params = (ttl_days,)
    managed, should_close = _managed_conn(conn)
    try:
        rows = managed.execute(
            f"""
            SELECT id, star_id, code, COALESCE(user_liked, 0) FROM titles
            WHERE {where}
            """,
            params,
        ).fetchall()
        return [{"id": r[0], "star_id": r[1], "code": r[2], "user_liked": r[3]} for r in rows]
    finally:
        if should_close:
            managed.close()


@trace_db
def blacklist_titles(entries: list[tuple[int, str, str]], conn=None) -> int:
    """Upsert (star_id, code, reason) rows into title_blacklist.

    Used when deliberately removing titles (e.g. purge-dead) so the next
    sync does not re-download and re-add them. db_write-compatible.
    """
    if not entries:
        return 0
    managed, should_close = _managed_conn(conn)
    try:
        with managed.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO title_blacklist (star_id, code, reason)
                SELECT %s, %s, %s
                WHERE EXISTS (SELECT 1 FROM stars WHERE id = %s)
                ON CONFLICT (star_id, code) DO UPDATE SET
                    reason = EXCLUDED.reason,
                    skip_count = title_blacklist.skip_count + 1,
                    last_seen = now()
                """,
                [(sid, code, reason, sid) for sid, code, reason in entries],
            )
        return len(entries)
    finally:
        if should_close:
            managed.close()


@trace_db
def delete_titles_by_ids(ids: list[int], conn=None) -> int:
    """Delete title rows by id. Returns deleted count."""
    if not ids:
        return 0
    managed, should_close = _managed_conn(conn)
    try:
        placeholders = ", ".join(["%s"] * len(ids))
        managed.execute(f"DELETE FROM titles WHERE id IN ({placeholders})", ids)
        return len(ids)
    finally:
        if should_close:
            managed.close()
