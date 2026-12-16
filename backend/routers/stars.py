"""backend/routers/stars.py — Actor aggregate data router

After the wide-table simplification, queries no longer JOIN magnets; read directly from titles.magnet.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Depends, Path
from fastapi.responses import Response
from pydantic import BaseModel, Field
from typing import Any
import xstream_core

from backend.routers.auth import require_auth
from core import get_logger
from core.db.connection import _conn as _db_conn
from core.db.write_queue import db_read, db_write
from core.events import publish_event
from scrapers.v2.extractors import normalize_actress_url

log = get_logger("stars-router")
router = APIRouter(prefix="/api/stars", tags=["stars"], dependencies=[Depends(require_auth)])

CODE_PATTERN = r"^[A-Za-z0-9_-]+$"

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")
IMAGES_DIR = os.path.join(SCRIPT_DIR, "images")


# ── Config helpers ──────────────────────────────────────────────────

def _load_config() -> dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_config(config: dict[str, Any]) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)


# ── Cache ───────────────────────────────────────────────────────────

# Every DB/config write path calls invalidate_stars_cache(); the TTL is only a
# safety net for writes that bypass it (e.g. out-of-process scripts).
_stars_cache: dict[str, Any] = {"body": None, "etag": None, "ts": 0.0, "gen": 0, "dirty": True}
CACHE_TTL = 1800
_build_lock = asyncio.Lock()
_refresh_task: asyncio.Task[None] | None = None


def invalidate_stars_cache(*, reset_covers: bool = True) -> None:
    global _cover_file_index_ts
    _stars_cache["dirty"] = True
    _stars_cache["gen"] += 1
    if reset_covers:
        with _cover_file_index_lock:
            _cover_file_index_ts = 0.0
    _schedule_background_refresh()


def _schedule_background_refresh() -> None:
    """Kick off a deduplicated background rebuild so the next GET /api/stars never blocks."""
    global _refresh_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _refresh_task is not None and not _refresh_task.done():
        return

    async def _bg() -> None:
        try:
            await _rebuild_stars_cache()
        except Exception as exc:
            log.warning(f"Background stars cache refresh failed: {exc}")

    _refresh_task = loop.create_task(_bg())


async def prewarm_stars_cache() -> None:
    """Warm /api/stars cache on startup so the first visitor never pays a cold miss."""
    try:
        await _rebuild_stars_cache()
        log.info("Stars API cache prewarmed")
    except Exception as exc:
        log.warning(f"Stars cache prewarm failed: {exc}")


# ── Response builder ────────────────────────────────────────────────

def _x_media_proxy(url: str) -> str:
    from backend.services import x_media

    return x_media.proxy_url(url)


def _rewrite_x_media_urls(x_profiles: dict[str, Any]) -> None:
    """Point X avatars/media at the local cache proxy (services/x_media.py).

    The DB keeps the original twimg URLs; only the payload is rewritten, so
    clients load images from this machine (Caddy-static after the first
    fetch) instead of hotlinking pbs.twimg.com.
    """
    for prof in x_profiles.values():
        if prof.get("avatar"):
            prof["avatar"] = _x_media_proxy(prof["avatar"])
        for post in prof.get("posts", []):
            post["media"] = [_x_media_proxy(u) for u in post.get("media") or []]

_cover_file_index: dict[str, tuple[bool, bool, bool, bool, bool]] = {}
_cover_file_index_ts: float = 0.0
_cover_file_index_lock = threading.Lock()
COVER_FILE_INDEX_TTL = 120.0


def _scan_cover_files(codes: set[str]) -> dict[str, tuple[bool, bool, bool, bool, bool]]:
    """Map each title code -> (has_full, has_thumb, has_mid, has_thumb_webp, has_mid_webp).

    Backed by ``xstream_core.py_scan_cover_files`` (Rust), which reports the
    JPEG artifacts; the .webp mirrors written by ``scripts/export_covers.py``
    are probed here (two stats per code, cached for the whole index TTL) so the
    Rust binding does not need to know about the newer format.
    """
    global _cover_file_index, _cover_file_index_ts
    titles_dir = os.path.join(IMAGES_DIR, "titles")
    now = time.time()
    with _cover_file_index_lock:
        if not _cover_file_index or now - _cover_file_index_ts >= COVER_FILE_INDEX_TTL:
            _cover_file_index = xstream_core.py_scan_cover_files(titles_dir)
            _cover_file_index_ts = now
        snapshot = _cover_file_index

    def _webp(code: str, suffix: str) -> bool:
        path = os.path.join(titles_dir, code.lower(), f"{code.lower()}{suffix}.webp")
        try:
            return os.path.getsize(path) > 0
        except OSError:
            return False

    out: dict[str, tuple[bool, bool, bool, bool, bool]] = {}
    for c in codes:
        has_full, has_thumb, has_mid = snapshot.get(c.upper(), (False, False, False))
        out[c.upper()] = (
            has_full,
            has_thumb,
            has_mid,
            has_thumb and _webp(c, "_thumb"),
            has_mid and _webp(c, "_mid"),
        )
    return out

def _iso_utc(value: Any) -> str | None:
    """Naive timestamps are UTC (session default). Home sort reads this as added_at."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat().replace("+00:00", "Z")


def _build_stars_response() -> list[dict[str, Any]]:
    config = _load_config()
    solo = [a for a in config.get("stars", []) if not a.get("type") or a.get("type") == "solo"]

    conn = _db_conn()
    try:
        # Only fields the frontend actually renders — the catalog is ~2k
        # titles and this JSON ships on every page load.
        #
        # Unplayable works never leave the backend: a title whose magnet was
        # checked dead (no live candidate) or that has no magnet at all is
        # invisible here, so the shelf never shows a work nobody can play.
        # Such rows are retired by the magnet TTL purge after
        # DEAD_PURGE_TTL_DAYS (docs/design/magnet-check.md). Liked titles are
        # the exception: they stay visible (and greyed) so the owner can
        # unlike them, and they are never purged.
        title_rows = conn.execute("""
        SELECT
            s.code,
            s.created_at,
            COALESCE(jsonb_agg(jsonb_build_object(
                'code', r.code,
                'title', r.title,
                'date', COALESCE(r.release_date, ''),
                'release_date_sort', COALESCE(r.release_date_sort, ''),
                'discovered_at', COALESCE(to_char(r.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), ''),
                'resolution', COALESCE(r.resolution, ''),
                'cover_w', r.cover_w,
                'cover_h', r.cover_h,
                -- BitTorrent info-hash only (40 hex): play/cache-tier lookups
                -- need the hash, never the full magnet URI. Full magnets carry
                -- a dn= title and 5+ trackers (~780B each, 1.4MB of a 2.5MB
                -- payload) and the catalog grows ~200 titles/week, so shipping
                -- them made every home page load slower over time. The full
                -- magnet is fetched per title on demand (copy-magnet button).
                'btih', COALESCE(
                    NULLIF(lower(r.magnet_hash), ''),
                    lower(substring(r.magnet from '(?i)btih:([0-9a-f]{40})')),
                    ''
                ),
                'magnet_status', COALESCE(r.magnet_status, ''),
                'user_liked', COALESCE(r.user_liked, 0)
            ) ORDER BY 
                r.release_date_sort DESC NULLS LAST,
                r.created_at DESC
            )
            FILTER (WHERE r.code IS NOT NULL), '[]'::jsonb) AS titles,
            MAX(r.created_at) AS max_title_created_at,
            MAX(r.release_date_sort) AS max_release_date_sort,
            s.profile
        FROM stars s
        LEFT JOIN titles r ON r.star_id = s.id
            AND (
                COALESCE(r.user_liked, 0) = 1
                OR (COALESCE(r.magnet_status, '') <> 'dead' AND COALESCE(r.magnet, '') <> '')
            )
        GROUP BY s.id, s.code, s.name, s.profile
        ORDER BY s.name
        """).fetchall()

        db_data: dict[str, dict[str, Any]] = {}
        for row in title_rows:
            db_data[row[0]] = {
                "titles": row[2],
                "added_at": _iso_utc(row[1]),
                "max_disc_ts": _iso_utc(row[3]),
                "max_release": row[4] or "",
                "profile": row[5] if isinstance(row[5], dict) else None,
            }

        from core import db
        x_profiles = db.load_x_profiles(conn)
        _rewrite_x_media_urls(x_profiles)

        cover_files = _scan_cover_files(
            {t["code"] for d in db_data.values() for t in d["titles"]}
        )

        result = []
        for a in solo:
            code = a["code"]
            data = db_data.get(code, {"titles": [], "added_at": None})

            titles = data.get("titles", [])
            for t in titles:
                # Prefer direct static URLs so clients skip the /api/cover 307
                # hop entirely; fall back to /api/cover (DB + disk backfill)
                # when the exported file is missing.
                code_lower = t["code"].lower()
                (has_full, has_thumb, has_mid,
                 has_thumb_webp, has_mid_webp) = cover_files.get(
                    t["code"].upper(), (False, False, False, False, False)
                )
                if has_full:
                    t["cover_url"] = f"/images/titles/{code_lower}/{code_lower}.jpg"
                else:
                    t["cover_url"] = f"/api/cover/{t['code']}"
                if has_thumb:
                    ext = "webp" if has_thumb_webp else "jpg"
                    t["cover_thumb_url"] = (
                        f"/images/titles/{code_lower}/{code_lower}_thumb.{ext}"
                    )
                if has_mid:
                    ext = "webp" if has_mid_webp else "jpg"
                    t["cover_mid_url"] = (
                        f"/images/titles/{code_lower}/{code_lower}_mid.{ext}"
                    )
                t["user_liked"] = bool(t.get("user_liked", 0))

            result.append({
                "name": a["name"],
                "jp": a.get("jp", ""),
                "handle": a.get("handle", ""),
                "code": code,
                "type": a.get("type", "solo"),
                "note": a.get("note", ""),
                "titles": titles,
                "added_at": data.get("added_at"),
                "profile": data.get("profile"),
                "x": x_profiles.get(code),
            })

        def _star_sort_key(star):
            meta = db_data.get(star.get("code"), {})
            # Exactly two keys: 1. Release date DESC, 2. Discovery timestamp DESC
            return (
                meta.get("max_release") or "",
                meta.get("max_disc_ts") or "",
            )

        result.sort(key=_star_sort_key, reverse=True)

        number = 1
        for star in result:
            star["number"] = None
            for t in star.get("titles", []):
                t["number"] = number
                if star["number"] is None:
                    star["number"] = number
                number += 1

        return result
    finally:
        conn.close()


# ── Routes ──────────────────────────────────────────────────────────

def _encode_stars_response() -> tuple[bytes, str]:
    body = json.dumps(
        _build_stars_response(), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return body, hashlib.blake2b(body, digest_size=16).hexdigest()


def _cache_fresh() -> bool:
    return (
        _stars_cache["body"] is not None
        and not _stars_cache["dirty"]
        and (time.time() - _stars_cache["ts"]) < CACHE_TTL
    )


async def _rebuild_stars_cache() -> tuple[bytes, str]:
    async with _build_lock:
        if _cache_fresh():
            return _stars_cache["body"], _stars_cache["etag"]
        gen = _stars_cache["gen"]
        body, etag = await asyncio.to_thread(_encode_stars_response)
        if _stars_cache["gen"] == gen:
            _stars_cache.update(body=body, etag=etag, ts=time.time(), dirty=False)
        else:
            # Another write happened mid-build; store snapshot for SWR and queue a follow-up.
            _stars_cache.update(body=body, etag=etag, ts=time.time(), dirty=True)
        return body, etag


async def _get_stars_payload() -> tuple[bytes, str]:
    """Return (body, etag) with Stale-While-Revalidate so TTL expiry never blocks users."""
    if _cache_fresh():
        return _stars_cache["body"], _stars_cache["etag"]
    # Stale-While-Revalidate: if TTL expired (not an explicit write invalidation) and we
    # already have a cached snapshot, serve it instantly (~1ms) and refresh in the background.
    if _stars_cache["body"] is not None and not _stars_cache["dirty"]:
        _schedule_background_refresh()
        return _stars_cache["body"], _stars_cache["etag"]
    return await _rebuild_stars_cache()


@router.get("")
async def get_stars(request: Request) -> Response:
    """Get all stars with their titles (write-invalidated cache + ETag/304)."""
    body, etag = await _get_stars_payload()
    headers = {"Cache-Control": "no-cache", "ETag": f'"{etag}"'}
    # Caddy's encode handler may suffix the ETag (e.g. "-zstd"), so match the
    # digest loosely instead of comparing the header verbatim.
    if etag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


@router.get("/titles/{code}/magnet")
async def get_title_magnet(code: str = Path(..., pattern=CODE_PATTERN)) -> dict[str, str]:
    """Full magnet URI for one title (the list payload carries only ``btih``).

    The home page needs a full magnet only when the owner copies one; keeping
    ~2k of them out of ``/api/stars`` cuts the payload roughly in half.
    """
    from core import db

    row = await db_read(db.load_title_magnet_by_code, code)
    if not row or not row.get("magnet"):
        raise HTTPException(status_code=404, detail=f"no magnet for {code}")
    return {"code": row["code"], "magnet": row["magnet"]}


# ── Add Star ────────────────────────────────────────────────────────

class AddStarRequest(BaseModel):
    star_page_url: str = Field(..., min_length=10)


class AddStarResponse(BaseModel):
    name: str
    code: str
    handle: str
    star_page_url: str
    titles_found: int


@router.post("/add")
async def add_star(request: AddStarRequest) -> AddStarResponse:
    """Add a new actor: parse ijavtorrent actress page URL, dedupe, write to config.json and DB, background sync titles."""
    # Tolerant URL parsing: the site links actress pages with a trailing
    # slash, users paste scheme-less / www. / uppercase forms, and the slug
    # changes when ijav renames a performer — all of it normalizes here.
    parsed = normalize_actress_url(request.star_page_url)
    if not parsed:
        raise HTTPException(
            status_code=400,
            detail="URL 必须是 ijavtorrent 演员页，例如 https://ijavtorrent.com/actress/julia-326",
        )
    url, slug, star_id = parsed
    handle = re.sub(r"[^a-z0-9]+", "_", slug.lower()).strip("_") or f"star_{star_id}"

    # Load config and deduplicate (by actress id — trailing slashes, http vs
    # https, www. hosts and slug renames all point at the same person)
    config = _load_config()
    stars = config.get("stars", [])
    for s in stars:
        existing = normalize_actress_url(s.get("star_page_url", ""))
        if existing and existing[2] == star_id:
            raise HTTPException(status_code=409, detail=f"{s.get('name', slug)} 已在库中")
        if s.get("star_page_url") == url or s.get("handle") == handle:
            raise HTTPException(status_code=409, detail="该 handle 已被占用")

    # Fetch page and extract info
    from scrapers.v2.fetchers import HttpxFetcher
    from scrapers.v2.extractors import IJavTorrentExtractor
    from selectolax.parser import HTMLParser

    async with HttpxFetcher() as fetcher:
        html = await fetcher.fetch(url)

    tree = HTMLParser(html)
    h1 = tree.css_first("h1")
    name = h1.text().strip() if h1 else slug.replace("-", " ").title()

    # Extract titles from page, use the first available title's code as the
    # star code. Skip hidden (VR/multi-star) items — a 共演 title like CAWB-035
    # is often the top item on several actress pages, so it collides with a
    # code already taken by another actor.
    from scrapers.v2.filters import hidden_reason

    roster_names = [n for s in stars for n in (s.get("name"), s.get("jp")) if n]
    extractor = IJavTorrentExtractor()
    items = extractor.extract(html)
    solo_items = [it for it in items if not hidden_reason(it, [name], roster_names)]
    if not solo_items:
        solo_items = [it for it in items if it.star_count <= 1] or items  # page may lack actress-link info; fall back

    # Pick the first code not already used by another actor
    existing_codes = {s.get("code") for s in stars}
    code = ""
    for it in solo_items:
        if it.code not in existing_codes:
            code = it.code
            break
    if not code:
        code = f"PENDING-{star_id}"
        if code in existing_codes:
            raise HTTPException(status_code=409, detail="Actor already exists")

    new_star = {
        "name": name,
        "jp": name,
        "handle": handle,
        "code": code,
        "type": "solo",
        "star_page_url": url,
    }

    # Write to config.json
    stars.append(new_star)
    config["stars"] = stars
    _save_config(config)

    # Write to database
    from core import db
    await db_write(db.upsert_star, name=name, handle=handle, code=code)

    invalidate_stars_cache()
    log.info(f"star added: {name} ({code}) from {url}")

    await publish_event("star.added", {
        "code": code,
        "name": name,
        "handle": handle,
    })

    # Background async sync for this actor's titles (hybrid: ijav page + sukebei RSS)
    async def _bg_sync() -> None:
        try:
            from scrapers.v2.fetchers import HttpxFetcher
            from scrapers.v2.tasks.sync_titles import sync_star
            from scrapers.v2.schemas import StarConfig

            star_cfg = StarConfig(**new_star)
            async with HttpxFetcher() as fetcher:
                result = await sync_star(fetcher, star_cfg)
                log.info(f"bg sync done: {name}: {result['count']} titles")
                # Titles now written to DB — invalidate cache so next read is fresh
                invalidate_stars_cache()
                # Notify all connected clients
                await publish_event("star.ready", {
                    "code": code,
                    "name": name,
                    "titles_count": result.get("count", 0),
                })
        except Exception as exc:
            log.error(f"bg sync failed: {name}: {exc}")

    asyncio.create_task(_bg_sync())

    return AddStarResponse(
        name=name,
        code=code,
        handle=handle,
        star_page_url=url,
        titles_found=len(items),
    )


# ── Delete Replay / Recycle Bin ─────────────────────────────────────


def _disk_cover_url(code: str) -> str | None:
    """Locally exported cover for a title code, best variant first.

    Mid beats thumb beats the plain original; WebP beats JPEG. Returns the
    browser path only when the file actually exists on disk, so a stored
    or derived URL never points at a 404.
    """
    c_lower = code.lower()
    base_dir = os.path.join(IMAGES_DIR, "titles", c_lower)
    for fname in (
        f"{c_lower}_mid.webp",
        f"{c_lower}_mid.jpg",
        f"{c_lower}_thumb.webp",
        f"{c_lower}_thumb.jpg",
        f"{c_lower}.jpg",
        f"{c_lower}.webp",
    ):
        if os.path.isfile(os.path.join(base_dir, fname)):
            return f"/images/titles/{c_lower}/{fname}"
    return None


def _parse_release_day(raw: str | None) -> datetime.date | None:
    """Parse a work release date (MM/DD/YYYY from ijav cards, ISO tolerated)."""
    if not raw:
        return None
    text = raw.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _star_delete_snapshot(code: str) -> dict[str, Any]:
    """Capture profile, title count, and a representative cover before deletion."""
    conn = _db_conn()
    try:
        row = conn.execute(
            "SELECT profile FROM stars WHERE code = %s",
            [code],
        ).fetchone()
        profile = row[0] if (row and isinstance(row[0], dict)) else None
        cnt_row = conn.execute(
            "SELECT count(*) FROM titles WHERE star_code = %s",
            [code],
        ).fetchone()
        titles_count = int(cnt_row[0]) if cnt_row else 0
        # Probe the newest few titles for an exported cover: the single
        # newest title often has no exported variant on disk yet, which used
        # to snapshot a null cover even when older titles had one.
        cover_rows = conn.execute(
            """
            SELECT code FROM titles
            WHERE star_code = %s
            ORDER BY release_date_sort DESC NULLS LAST, id DESC
            LIMIT 5
            """,
            [code],
        ).fetchall()
        cover_url = None
        for cover_row in cover_rows:
            if cover_row and cover_row[0]:
                cover_url = _disk_cover_url(str(cover_row[0]))
                if cover_url:
                    break
        return {
            "profile": profile,
            "titles_count": titles_count,
            "cover_url": cover_url,
        }
    finally:
        conn.close()


@router.get("/deleted")
async def get_deleted_stars(
    limit: int = Query(120, ge=1, le=500),
    q: str = Query("", max_length=100),
    include_restored: bool = Query(True),
) -> dict[str, Any]:
    """List recently deleted stars (delete replay / recycle bin)."""
    from core.db.deleted_stars import list_deleted_stars

    items = await db_read(
        list_deleted_stars,
        limit=limit,
        query=q,
        include_restored=include_restored,
    )
    config = _load_config()
    active_stars = config.get("stars", [])
    active_codes = {s.get("code") for s in active_stars if s.get("code")}
    active_urls = {s.get("star_page_url") for s in active_stars if s.get("star_page_url")}
    for item in items:
        item["already_followed"] = (
            item["code"] in active_codes
            or (bool(item["star_page_url"]) and item["star_page_url"] in active_urls)
        )
        # Cover repair: upgrade legacy _thumb URLs to _mid when present, and
        # backfill missing covers from any locally exported variant of the
        # representative code or its merged sibling codes. A stored URL whose
        # file is gone becomes None so the UI shows its placeholder instead
        # of a broken image.
        sibling_codes = item.pop("sibling_codes", []) or []
        best: str | None = None
        for cand in [item["code"], *sibling_codes]:
            url = _disk_cover_url(cand) if cand else None
            if url and "_mid" in url:
                best = url
                break
            best = best or url
        stored = item.get("cover_url") or ""
        if best:
            item["cover_url"] = best
        elif stored and not os.path.isfile(os.path.join(SCRIPT_DIR, stored.lstrip("/"))):
            item["cover_url"] = None
    return {"items": items, "total": len(items)}


_DELETED_WORKS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_DELETED_WORKS_TTL = 600.0
# Preview fetches are on-demand (scrolling the replay shelves). Cap how many
# can hit ijavtorrent at once across all clients/tabs; each request takes
# only the newest page (IJAV_PREVIEW_MAX_PAGES), so one slot = one page fetch.
_DELETED_WORKS_FETCH_CONCURRENCY = 4
_DELETED_WORKS_SEMS: dict[int, asyncio.Semaphore] = {}


def _deleted_works_sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _DELETED_WORKS_SEMS.get(id(loop))
    if sem is None:
        sem = asyncio.Semaphore(_DELETED_WORKS_FETCH_CONCURRENCY)
        _DELETED_WORKS_SEMS[id(loop)] = sem
    return sem


@router.get("/deleted/{deleted_id}/works")
async def get_deleted_star_works(
    deleted_id: int,
    refresh: bool = Query(False),
) -> dict[str, Any]:
    """Sync-pull a deleted star's latest ijav works for the restore decision.

    Uses the sync pipeline's newest-first fetch (`fetch_star_page`,
    `sortby=created`) but only the first page (`IJAV_PREVIEW_MAX_PAGES`):
    page 1 always holds the fresh releases, so titles added since the
    deletion surface first and are flagged `is_new` without paying for the
    2-3 extra page fetches a full catalog sync does. Concurrent preview
    fetches share a process-wide semaphore so a fast scroll cannot fan out
    into unbounded ijavtorrent traffic. Preview lifts the library's
    collection-category filters (VR, co-star/multi-star, gravure) so the user
    sees every work of the deleted actress, but keeps the >=1080p policy:
    only works with an eligible magnet are returned, picked with the sync
    scoring (same as search/sink). Library sync still applies the strict
    collection filters after a restore. Covers prefer a locally exported file
    and otherwise go through the validated `/api/search/cover` proxy
    (invalid-host URLs yield None, never a broken image). `refresh=1`
    bypasses the 10-minute preview cache (the UI's sync button).
    """
    from core.db.deleted_stars import get_deleted_star

    entry = await db_read(get_deleted_star, deleted_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Deleted star record not found")
    entry.pop("sibling_codes", None)

    url = (entry.get("star_page_url") or "").strip()
    if not url:
        return {"star": entry, "works": [], "new_count": 0, "total": 0}

    now = time.monotonic()
    cached = _DELETED_WORKS_CACHE.get(url)
    if cached and not refresh and (now - cached[0]) < _DELETED_WORKS_TTL:
        works = cached[1]
        return {
            "star": entry,
            "works": works,
            "new_count": sum(1 for w in works if w.get("is_new")),
            "total": len(works),
        }

    # Deferred: search.py imports this module (circular at module load).
    from backend.routers.search import proxied_cover
    from scrapers.v2.fetchers import HttpxFetcher
    from scrapers.v2.schemas import StarConfig
    from scrapers.v2.sinks import TitleSyncSink
    from scrapers.v2.tasks.sync_titles import IJAV_PREVIEW_MAX_PAGES, fetch_star_page

    star_cfg = StarConfig(
        name=entry.get("name") or url,
        code=entry.get("code") or "",
        handle=entry.get("handle") or "",
        jp=entry.get("jp") or "",
        star_page_url=url,
    )
    try:
        async with HttpxFetcher(timeout=30.0) as fetcher:
            raw_items = await fetch_star_page(
                fetcher,
                star_cfg,
                _deleted_works_sem(),
                known_codes=None,
                max_pages=IJAV_PREVIEW_MAX_PAGES,
            )
    except Exception as exc:
        log.warning(f"get_deleted_star_works: failed to fetch {url}: {exc}")
        raise HTTPException(status_code=502, detail="Failed to fetch actress page")

    deleted_on = _parse_release_day((entry.get("deleted_at") or "")[:10])

    works: list[dict[str, Any]] = []
    for it in raw_items:
        # Replay preview shows every category (co-star/VR/gravure): only the
        # >=1080p magnet policy gates a work here. No eligible magnet = skip.
        scored = sorted(
            it.magnets, key=lambda m: TitleSyncSink._score_magnet(m), reverse=True
        )
        eligible = [m for m in scored if TitleSyncSink._meets_min(m)]
        if not eligible:
            continue
        best = eligible[0]
        cover = _disk_cover_url(it.code) or proxied_cover(it.cover_url)
        released_on = _parse_release_day(it.release_date)
        works.append({
            "code": it.code,
            "title": it.title or "",
            "date": it.release_date or "",
            "cover_url": cover,
            "magnet": best.magnet or "",
            "resolution": best.resolution or "",
            "is_new": bool(
                deleted_on and released_on and released_on > deleted_on
            ),
        })

    _DELETED_WORKS_CACHE[url] = (now, works)
    if len(_DELETED_WORKS_CACHE) > 64:
        oldest = min(_DELETED_WORKS_CACHE, key=lambda k: _DELETED_WORKS_CACHE[k][0])
        _DELETED_WORKS_CACHE.pop(oldest, None)

    return {
        "star": entry,
        "works": works,
        "new_count": sum(1 for w in works if w["is_new"]),
        "total": len(works),
    }


@router.post("/deleted/{deleted_id}/restore")
async def restore_deleted_star(deleted_id: int) -> dict[str, Any]:
    """Restore a previously deleted star by re-following its ijavtorrent URL."""
    from core.db.deleted_stars import get_deleted_star, mark_deleted_star_restored

    entry = await db_read(get_deleted_star, deleted_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Deleted star record not found")

    url = (entry.get("star_page_url") or "").strip()
    if not url:
        raise HTTPException(
            status_code=400,
            detail="Missing source URL for this historical entry; please search and follow manually",
        )

    try:
        added = await add_star(AddStarRequest(star_page_url=url))
    except HTTPException as exc:
        if exc.status_code == 409:
            await db_write(mark_deleted_star_restored, deleted_id)
            return {
                "restored": True,
                "already_active": True,
                "code": entry["code"],
                "name": entry["name"],
            }
        raise

    # Restore saved aura/profile metadata if present
    profile = entry.get("profile")
    if isinstance(profile, dict) and profile:
        from psycopg.types.json import Jsonb

        def _restore_profile(star_code: str, prof: dict[str, Any]) -> None:
            conn = _db_conn()
            try:
                conn.execute(
                    "UPDATE stars SET profile = %s WHERE code = %s",
                    [Jsonb(prof), star_code],
                )
            finally:
                conn.close()

        try:
            await db_write(_restore_profile, added.code, profile)
            invalidate_stars_cache()
        except Exception as e:
            log.warning(f"restore_deleted_star: failed to restore profile for {added.code}: {e}")

    await db_write(mark_deleted_star_restored, deleted_id)
    return {
        "restored": True,
        "already_active": False,
        "code": added.code,
        "name": added.name,
        "handle": added.handle,
        "titles_found": added.titles_found,
    }


@router.delete("/deleted/{deleted_id}")
async def dismiss_deleted_star(deleted_id: int) -> dict[str, Any]:
    """Permanently remove a record from the delete replay history."""
    from core.db.deleted_stars import purge_deleted_star_entry

    removed = await db_write(purge_deleted_star_entry, deleted_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Deleted star record not found")
    return {"id": deleted_id, "removed": True}


# ── Delete Star ─────────────────────────────────────────────────────

def _star_magnet_hashes(code: str) -> list[str]:
    from core.db.archive_state import _extract_hash

    conn = _db_conn()
    try:
        rows = conn.execute(
            "SELECT magnet_hash, all_magnets FROM titles WHERE star_code = %s",
            [code],
        ).fetchall()
        seen: set[str] = set()
        hashes: list[str] = []
        for h, all_mags in rows:
            if h:
                hl = str(h).strip().lower()
                if hl and hl not in seen:
                    seen.add(hl)
                    hashes.append(hl)
            if isinstance(all_mags, list):
                for item in all_mags:
                    if not isinstance(item, dict):
                        continue
                    alt_h = _extract_hash(str(item.get("magnet") or item.get("url") or ""))
                    if alt_h and alt_h not in seen:
                        seen.add(alt_h)
                        hashes.append(alt_h)
        return hashes
    finally:
        conn.close()


@router.delete("/{code}")
async def delete_star(
    request: Request,
    code: str = Path(..., pattern=CODE_PATTERN),
) -> dict[str, Any]:
    """Delete an actor: snapshot to deleted_stars, remove from config/DB, purge caches async."""
    config = _load_config()
    stars = config.get("stars", [])
    target = next((s for s in stars if s.get("code") == code), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Actor not found")

    # Capture snapshot & magnet hashes before DB deletion
    engine = request.app.state.engine
    snapshot: dict[str, Any] = {"profile": None, "titles_count": 0, "cover_url": None}
    magnet_hashes: list[str] = []
    try:
        snapshot = await db_read(_star_delete_snapshot, code)
    except Exception as e:
        log.warning(f"delete_star: failed to snapshot {code}: {e}")
    try:
        magnet_hashes = await db_read(_star_magnet_hashes, code)
    except Exception as e:
        log.warning(f"delete_star: failed to query magnet hashes for {code}: {e}")

    # Persist to delete replay history before removing
    from core.db.deleted_stars import record_deleted_star

    deleted_id: int | None = None
    try:
        deleted_id = await db_write(
            record_deleted_star,
            code=code,
            name=target.get("name") or code,
            jp=target.get("jp") or "",
            handle=target.get("handle") or "",
            star_page_url=target.get("star_page_url") or "",
            profile=snapshot.get("profile"),
            titles_count=snapshot.get("titles_count", 0),
            cover_url=snapshot.get("cover_url"),
        )
    except Exception as e:
        log.warning(f"delete_star: failed to record deleted_stars for {code}: {e}")

    config["stars"] = [s for s in stars if s.get("code") != code]
    _save_config(config)

    from core import db
    deleted = await db_write(db.delete_star_by_code, code)
    if not deleted:
        log.warning(f"star {code} removed from config but not found in db")

    invalidate_stars_cache()
    log.info(f"star deleted: {code} (history id={deleted_id})")

    await publish_event("star.deleted", {
        "code": code,
        "name": target.get("name") or code,
        "deleted_id": deleted_id,
    })

    # Purge L1/L3 caches and archive_state asynchronously so HTTP returns immediately.
    if magnet_hashes:
        async def _bg_purge() -> None:
            from backend.services import bt_client
            from core.db.archive_state import delete_archive_states

            sem = asyncio.Semaphore(8)
            purged = 0
            absent = 0
            failures: list[str] = []

            async def _purge_one(hash_str: str) -> None:
                nonlocal purged, absent
                async with sem:
                    try:
                        if bt_client.is_enabled():
                            res = await bt_client.purge_hash(hash_str)
                            if res.get("l1_deleted") or res.get("l3_deleted"):
                                purged += 1
                            elif res.get("l1_already_absent"):
                                absent += 1
                        else:
                            if await asyncio.to_thread(engine.remove_torrent, hash_str):
                                purged += 1
                            else:
                                absent += 1
                    except Exception as e:  # noqa: BLE001 - reported, never fatal
                        failures.append(f"{hash_str[:12]}...: {e}")

            await asyncio.gather(*(_purge_one(h) for h in magnet_hashes))
            log.info(
                f"delete_star: purged {purged}/{len(magnet_hashes)} cached torrent(s) for {code}"
                f" (already absent: {absent})"
            )
            if failures:
                log.warning(
                    f"delete_star: {len(failures)} purge failure(s) for {code}: "
                    + "; ".join(failures[:5])
                    + (" …" if len(failures) > 5 else "")
                )
            try:
                removed_arch = await db_write(delete_archive_states, magnet_hashes)
                if removed_arch:
                    log.info(f"delete_star: removed {removed_arch} archive_state row(s) for {code}")
            except Exception as e:
                log.warning(f"delete_star: failed to clean archive_state for {code}: {e}")

        asyncio.create_task(_bg_purge())

    return {
        "code": code,
        "name": target.get("name") or code,
        "deleted": True,
        "deleted_id": deleted_id,
    }


# ── Like Title ──────────────────────────────────────────────────────

class LikeRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=32, pattern=CODE_PATTERN)
    liked: bool = True


class LikeResponse(BaseModel):
    code: str
    liked: bool
    downloaded: bool


def _title_magnet(code: str) -> tuple[str | None, str | None] | None:
    conn = _db_conn()
    try:
        return conn.execute(
            "SELECT magnet, magnet_hash FROM titles WHERE code = %s", [code]
        ).fetchone()
    finally:
        conn.close()


def _set_title_liked(code: str, liked: bool) -> None:
    conn = _db_conn()
    try:
        conn.execute(
            "UPDATE titles SET user_liked = %s WHERE code = %s", [1 if liked else 0, code]
        )
    finally:
        conn.close()


@router.post("/like")
async def like_title(request: LikeRequest, req: Request) -> LikeResponse:
    """Like / unlike a title; if magnet exists after liking, trigger download immediately."""
    code = request.code.strip().upper()
    liked = request.liked

    row = await db_read(_title_magnet, code)
    if not row:
        raise HTTPException(status_code=404, detail="作品不存在")
    magnet, magnet_hash = row

    await db_write(_set_title_liked, code, liked)
    invalidate_stars_cache(reset_covers=False)

    engine = req.app.state.engine
    from backend.services import bt_client
    if magnet_hash:
        if bt_client.is_enabled():
            await bt_client.set_pin(magnet_hash, pinned=liked)
        else:
            try:
                await asyncio.to_thread(engine.set_liked, magnet_hash, liked)
            except Exception as exc:
                log.warning(f"like_title: set_liked failed for {code}: {exc}")

    downloaded = False
    if liked and magnet:
        try:
            from backend.routers.torrents import _resolve_magnet
            resolved = await db_read(_resolve_magnet, magnet)
            if bt_client.is_enabled():
                if bt_client.get_omesh_url():
                    # Route archival through the load-aware L3 sweeper so burst likes
                    # never flood DHT/disk slots on cc/cc2/rn.
                    if magnet_hash:
                        await bt_client.set_pin(magnet_hash, pinned=True)
                    bt_client.trigger_l3_sweep_now()
                    downloaded = True
                    log.info(f"like_title: queued load-aware L3 archive sweep for {code}")
                else:
                    res = await bt_client.add_torrent(resolved, prefetch=False)
                    if res and res.get("hash"):
                        await bt_client.set_pin(res["hash"], pinned=True)
                        downloaded = True
                        log.info(f"like_title: auto-download via xstream_bt {code} -> {res['hash'][:12]}...")
            else:
                info = await asyncio.to_thread(engine.add_torrent, resolved, prefetch=False)
                if info:
                    hash_str = info["hash"]
                    await asyncio.to_thread(engine.resume_download, hash_str, 0.0, 0.0)
                    downloaded = True
                    log.info(f"like_title: auto-download {code} -> {hash_str[:12]}...")
                else:
                    log.warning(f"like_title: auto-download failed for {code}")
        except Exception as exc:
            log.warning(f"like_title: auto-download error for {code}: {exc}")

    # When unliking, immediately clean up downloaded cache
    if not liked and magnet_hash:
        try:
            if bt_client.is_enabled():
                try:
                    await bt_client.cache_delete(magnet_hash)
                    log.info(f"like_title: auto-remove via xstream_bt {code} -> {magnet_hash[:12]}...")
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
            else:
                removed = await asyncio.to_thread(engine.remove_torrent, magnet_hash)
                if removed:
                    log.info(f"like_title: auto-remove {code} -> {magnet_hash[:12]}...")
        except Exception as exc:
            log.warning(f"like_title: auto-remove error for {code}: {exc}")

    return LikeResponse(
        code=code,
        liked=liked,
        downloaded=downloaded,
    )


class StarProfileRequest(BaseModel):
    birth_year: int | None = None
    height_cm: int | None = None
    cup: str | None = None
    measurements: str | None = None
    debut_year: int | None = None
    style: str | None = None
    bio: str | None = None


def _update_star_profile(code: str, profile: dict[str, Any]) -> dict[str, Any] | None:
    from psycopg.types.json import Jsonb
    conn = _db_conn()
    try:
        row = conn.execute(
            """
            UPDATE stars
            SET profile = %s, updated_at = CURRENT_TIMESTAMP
            WHERE UPPER(code) = %s
            RETURNING code, profile
            """,
            [Jsonb(profile), code.upper()],
        ).fetchone()
        conn.commit()
        if not row:
            return None
        return row[1] if isinstance(row[1], dict) else profile
    finally:
        conn.close()


@router.patch("/{star_code}/profile")
async def update_star_profile(star_code: str, req: StarProfileRequest) -> dict[str, Any]:
    """Update a star's optional persona metadata (age, height, body, debut, bio) for chromatic aura."""
    cleaned: dict[str, Any] = {}
    if req.birth_year is not None and 1965 <= req.birth_year <= 2015:
        cleaned["birth_year"] = req.birth_year
    if req.height_cm is not None and 130 <= req.height_cm <= 210:
        cleaned["height_cm"] = req.height_cm
    if req.cup and req.cup.strip():
        cleaned["cup"] = req.cup.strip().upper()[:2]
    if req.measurements and req.measurements.strip():
        cleaned["measurements"] = req.measurements.strip()[:48]
    if req.debut_year is not None and 1995 <= req.debut_year <= 2035:
        cleaned["debut_year"] = req.debut_year
    if req.style and req.style.strip():
        cleaned["style"] = req.style.strip().lower()[:32]
    if req.bio and req.bio.strip():
        cleaned["bio"] = req.bio.strip()[:160]

    saved = await db_write(_update_star_profile, star_code, cleaned)
    if saved is None:
        raise HTTPException(status_code=404, detail="Star not found")
    invalidate_stars_cache(reset_covers=False)
    return {"code": star_code.upper(), "profile": saved}
