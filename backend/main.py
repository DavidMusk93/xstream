from __future__ import annotations

import asyncio
import os
import signal
import sys
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send
import time
import uuid

from backend.routers import stream_router, check_router, torrents_router, cache_router, auth_router, log_router, sync_router, track_router, stars, search, social, test_router, events_router, magnets_router, play, files_vault, notify as notify_router, comments as comments_router
from backend.services.torrent_engine import TorrentEngine
from core import get_logger, set_trace_id
from core.db.connection import _conn as _db_conn
from core.db.crud import _write_cover_to_disk as _crud_write_cover

log = get_logger("backend")
access_log = get_logger("backend-access")

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(SCRIPT_DIR, "cache", "torrent")
IMAGES_DIR = os.path.join(SCRIPT_DIR, "images")


def _guess_image_mime(data: bytes) -> str:
    """Guess image MIME type from binary header."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data.startswith(b"RIFF") and len(data) > 12 and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    return "image/jpeg"  # Default fallback


class _DisabledLegacyEngine:
    """No-op placeholder when Rust xstream_bt handles all BitTorrent traffic.

    Prevents legacy libtorrent from binding UDP/TCP ports 6881/6882 or spawning
    background alert/preload threads while keeping router attributes compatible.
    """

    def __init__(self, cache_dir: str) -> None:
        import threading

        self.cache_dir = cache_dir
        self.torrents: dict[str, dict] = {}
        self.lock = threading.Lock()

    def set_liked(self, _hash_str: str, _liked: bool) -> None:
        return None

    def remove_torrent(self, _hash_str: str) -> bool:
        return False

    def gc_orphaned_torrents(self) -> int:
        return 0

    def shutdown(self) -> None:
        return None


def _get_engine() -> TorrentEngine | _DisabledLegacyEngine:
    """Create TorrentEngine singleton (or no-op stub when xstream_bt is enabled)."""
    from backend.services import bt_client

    if bt_client.is_enabled():
        log.info("XSTREAM_BT_URL enabled — skipping legacy libtorrent TorrentEngine")
        return _DisabledLegacyEngine(CACHE_DIR)
    return TorrentEngine(CACHE_DIR, max_size_gb=0)


class AccessLogMiddleware:
    """Pure ASGI access-log middleware (zero streaming/SSE buffering overhead)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        client_info = scope.get("client")
        client = client_info[0] if client_info else "-"
        method = scope.get("method", "-")
        path = scope.get("path", "-")

        tid = ""
        for k, v in scope.get("headers") or ():
            if k == b"x-trace-id":
                tid = v.decode("latin-1", errors="ignore")
                break
        if not tid:
            tid = uuid.uuid4().hex[:16]
        set_trace_id(tid)

        status_code = 500
        logged = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, logged
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 200))
                headers = list(message.get("headers") or ())
                headers.append((b"x-trace-id", tid.encode("latin-1")))
                message = {**message, "headers": headers}
                if not logged:
                    logged = True
                    elapsed = (time.perf_counter() - start) * 1000
                    access_log.info(f"{method} {path} {client} -> {status_code} ({elapsed:.1f}ms)")
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            elapsed = (time.perf_counter() - start) * 1000
            access_log.error(
                f"{method} {path} {client} -> {type(exc).__name__}: {exc} ({elapsed:.1f}ms)",
                exc_info=True,
            )
            raise


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application lifecycle."""
    # Startup
    log.info("Backend starting up...")

    # Scale the default thread pool — most of our work is blocking file I/O
    # (read_video_range, find_video_state, PostgreSQL queries, libtorrent calls).
    # Default min(32, cpu+4) = 7 on a 3-core box is far too small under load.
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=32, thread_name_prefix="star-io"))
    log.info("Thread pool scaled to 32 workers")

    engine = _get_engine()
    app.state.engine = engine
    # Let the magnet checker's post-check TTL sweep GC orphaned torrents.
    from backend.routers.magnets import set_engine as _set_check_engine
    _set_check_engine(engine)
    log.info(f"TorrentEngine initialized, cache dir: {CACHE_DIR}")

    # Initialize the PostgreSQL connection pool and schema (idempotent)
    from core import db as _db
    _db.get_pool()
    _db.init_schema()
    log.info("PostgreSQL schema initialized")

    # Start the durable Telegram outbox worker
    from backend.services import notify as _notify
    _notify.start_worker()

    # Load user-liked titles into the engine protection set
    liked_rows: list[tuple[str | None, str | None]] = []
    try:
        conn = _db_conn()
        try:
            liked_rows = conn.execute(
                """
                SELECT magnet, magnet_hash
                FROM titles
                WHERE user_liked = 1 AND magnet_hash IS NOT NULL
                ORDER BY updated_at DESC
                """
            ).fetchall()
            from backend.services import bt_client
            for _m, h in liked_rows:
                if h:
                    engine.set_liked(h, True)
                    if bt_client.is_enabled():
                        await bt_client.set_pin(h, pinned=True)
            log.info(f"Loaded {len(liked_rows)} liked torrents into cache protection set")
        finally:
            conn.close()
    except Exception as e:
        log.warning(f"Failed to load liked torrents: {e}")

    # After preload finishes, resume all liked torrents so they start
    # downloading instead of staying paused until the user clicks play.
    async def _resume_liked_after_preload() -> None:
        try:
            from backend.services import bt_client
            if bt_client.is_enabled():
                bt_client.start_progress_broadcaster()

                def _fetch_liked_for_l3() -> list[tuple[str | None, str | None]]:
                    conn = _db_conn()
                    try:
                        return conn.execute(
                            """
                            SELECT magnet, magnet_hash
                            FROM titles
                            WHERE user_liked = 1 AND magnet_hash IS NOT NULL AND magnet_hash <> ''
                            ORDER BY updated_at DESC
                            """
                        ).fetchall()
                    finally:
                        conn.close()

                bt_client.start_liked_l3_sweeper(_fetch_liked_for_l3)
                if bt_client.get_omesh_url():
                    # When omesh L3 archival is enabled, let the load-aware L3 sweeper
                    # manage liked downloads across cc/cc2/rn instead of prewarming on cc.
                    return
                from backend.routers.torrents import _resolve_magnet
                from core.db.write_queue import db_read

                # Respect disk watermark (85%) and cap concurrent background
                # preloads so liked titles only warm head+tail (~166 MiB each)
                # without exhausting disk or starving playback.
                max_concurrent_liked = 2
                prewarm_cap_bytes = 166 * 1024 * 1024
                metrics = await bt_client.cache_metrics()
                used = int(metrics.get("used_bytes") or 0)
                limit = int(metrics.get("max_bytes") or 0)
                if limit > 0 and used >= int(limit * 0.85):
                    log.info(
                        f"Skipping liked preload: cache at {metrics.get('used_human')} / "
                        f"{metrics.get('max_human')} (>= 85% watermark)"
                    )
                    return

                existing_local: dict[str, int] = {}
                try:
                    cache_data = await bt_client.cache_list()
                    for item in cache_data.get("items") or []:
                        if item.get("hash"):
                            existing_local[str(item["hash"]).lower()] = int(item.get("local_size") or 0)
                except Exception:
                    pass

                resumed = 0
                for magnet, h in liked_rows:
                    if not h:
                        continue
                    try:
                        raw = magnet or f"magnet:?xt=urn:btih:{h}"
                        resolved = await db_read(_resolve_magnet, raw)
                        already_warm = existing_local.get(h.lower(), 0) >= prewarm_cap_bytes
                        prefetch = already_warm or resumed >= max_concurrent_liked
                        out = await bt_client.add_torrent(resolved, prefetch=prefetch)
                        await bt_client.set_pin(h, pinned=True)
                        if not prefetch and float(out.get("progress") or 0.0) < 99.9:
                            resumed += 1
                    except Exception as exc:
                        log.warning(f"Failed to resume liked torrent {h[:12]} in xstream_bt: {exc}")
                    await asyncio.sleep(0.2)
                log.info(f"Preloaded {resumed} active liked torrents (cap={max_concurrent_liked}) in xstream_bt")
                return

            await asyncio.to_thread(engine._preload_thread.join)
            await asyncio.sleep(1)
            await asyncio.to_thread(engine.resume_liked_torrents)
        except Exception as e:
            log.warning(f"Failed to resume liked torrents: {e}")

    asyncio.create_task(_resume_liked_after_preload())

    # Start the scheduled title sync (default 4h; records runs in sync_runs table)
    from backend.routers.sync import start_sync_scheduler
    start_sync_scheduler()

    async def _startup_magnet_check() -> None:
        try:
            from backend.routers.magnets import trigger_check
            await trigger_check("changed")
        except Exception as e:
            log.warning(f"Startup magnet check failed to start: {e}")

    asyncio.create_task(_startup_magnet_check())

    # Clean up orphan torrents on startup (caused by historical bugs or interrupted deletion flows)
    try:
        from backend.services import bt_client as _bt_client
        if _bt_client.is_enabled():
            gc_res = await _bt_client.gc_orphaned_caches()
            log.info(
                f"Startup GC removed {gc_res.get('removed', 0)} orphan(s) "
                f"(l1={gc_res.get('l1_removed', 0)}, l3={gc_res.get('l3_removed', 0)}, "
                f"archive_state={gc_res.get('archive_state_removed', 0)})"
            )
        else:
            removed = await asyncio.to_thread(engine.gc_orphaned_torrents)
            log.info(f"Startup GC removed {removed} orphan torrent(s)")
    except Exception as e:
        log.warning(f"Startup GC failed: {e}")

    # Relay ostore object events onto the SSE bus (/files live updates)
    from backend.services import ostore_bridge
    bridge = ostore_bridge.from_env()
    if bridge is not None:
        bridge.start()

    # Prewarm /api/stars and /api/social/x/creators caches in the background so
    # the first page open hits RAM (~1ms).
    asyncio.create_task(stars.prewarm_stars_cache())
    asyncio.create_task(social.prewarm_creators_cache())

    yield

    # Shutdown
    log.info("Backend shutting down...")
    await _notify.stop_worker()
    from backend.services import bt_client
    await bt_client.close_client()
    if bridge is not None:
        await bridge.stop()
    from backend.routers.magnets import shutdown_checker
    shutdown_checker()
    engine.shutdown()
    log.info("TorrentEngine stopped")
    from core import db as _db
    _db.close_pool()


async def _global_exception_handler(request: Request, exc: Exception):
    """Global exception handler: log unhandled exceptions and return a unified error response."""
    access_log.error(
        f"Unhandled exception on {request.method} {request.url.path}: {type(exc).__name__}: {exc}",
        exc_info=True,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"},
    )


app = FastAPI(
    title="xstream Backend",
    description="BitTorrent cache + video streaming API",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS: default to same-origin dev origins; production should set CORS_ORIGINS env var.
# Using "*" with credentials is unsafe and is intentionally not supported.
_cors_raw = os.environ.get("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
_cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()] or ["http://localhost:3000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Access logging middleware
app.add_middleware(AccessLogMiddleware)

# Global exception handler
app.add_exception_handler(Exception, _global_exception_handler)

# API routes
app.include_router(stream_router)
app.include_router(check_router)
app.include_router(torrents_router)
app.include_router(cache_router)
app.include_router(auth_router)
app.include_router(log_router)
app.include_router(stars.router)
app.include_router(search.router)
app.include_router(social.router)
app.include_router(sync_router)
app.include_router(track_router)
app.include_router(test_router)
app.include_router(events_router)
app.include_router(magnets_router)
app.include_router(play.router)
app.include_router(play.files_router)
app.include_router(files_vault.router)
app.include_router(notify_router.router)
app.include_router(comments_router.router)

# Static files
if os.path.exists(IMAGES_DIR):
    app.mount("/images", StaticFiles(directory=IMAGES_DIR), name="images")

# NOTE: /cache is intentionally NOT mounted as StaticFiles to prevent
# direct download of video files. Use /api/cache/* and /stream/* instead.


@app.get("/api/health")
async def health():
    """Health check endpoint."""
    return {
        "status": "ok",
        "x_inject_agent_brief": "/api/social/x/agent-brief",
    }


# In-memory LRU cache: avoid repeatedly reading the same cover from disk.
# Covers are immutable, so a modest cache dramatically reduces disk I/O.
_cover_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_COVER_CACHE_MAX = 200


def _cover_disk_path(code_upper: str, thumb: bool = False) -> str:
    """Return the canonical on-disk JPEG path for a title code."""
    code_lower = code_upper.lower()
    suffix = "_thumb" if thumb else ""
    return os.path.join(IMAGES_DIR, "titles", code_lower, f"{code_lower}{suffix}.jpg")


def _read_cover_from_disk(code_upper: str) -> tuple[bytes, str] | None:
    """Read cover from the canonical disk path."""
    file_path = _cover_disk_path(code_upper)
    try:
        if os.path.exists(file_path):
            with open(file_path, "rb") as f:
                return f.read(), "image/jpeg"
    except Exception:
        pass
    return None


def _read_cover_from_db(code_upper: str) -> tuple[bytes, str] | None:
    """Synchronous function: read cover from disk first, then the DB, and backfill disk."""
    # 1. Prefer disk: covers exported to images/titles/ live here.
    disk_result = _read_cover_from_disk(code_upper)
    if disk_result:
        return disk_result

    # 2. Fallback to the title_covers blob (raw bytes).
    try:
        conn = _db_conn()
        try:
            row = conn.execute(
                """
                SELECT c.cover_data FROM title_covers c
                JOIN titles t ON t.id = c.title_id
                WHERE t.code = %s AND c.cover_data IS NOT NULL
                LIMIT 1
                """,
                (code_upper,),
            ).fetchone()
            if row and row[0]:
                image_bytes = bytes(row[0])
                # Backfill disk (normalized JPEG + thumb) so subsequent
                # requests avoid the DB entirely.
                _crud_write_cover(code_upper, image_bytes)
                return image_bytes, _guess_image_mime(image_bytes)
        finally:
            conn.close()
    except Exception:
        pass

    return None


def _get_cached_cover(code_upper: str) -> tuple[bytes, str] | None:
    """LRU cache lookup: move hit to the end (most recently used)."""
    if code_upper in _cover_cache:
        value = _cover_cache.pop(code_upper)
        _cover_cache[code_upper] = value
        return value
    return None


def _set_cached_cover(code_upper: str, value: tuple[bytes, str]) -> None:
    """LRU cache insert: evict oldest entry when over capacity."""
    if code_upper in _cover_cache:
        _cover_cache.move_to_end(code_upper)
        return
    if len(_cover_cache) >= _COVER_CACHE_MAX:
        _cover_cache.popitem(last=False)
    _cover_cache[code_upper] = value


@app.get("/api/cover/{code}")
async def cover_image(code: str, thumb: int = 0):
    """Canonical cover endpoint: redirect to static file when cached, else serve from DB.

    This is the single source of truth for cover URLs. If the normalized JPEG
    already exists on disk, redirect to `/images/titles/{code}/{code}.jpg` so
    Caddy can serve it directly. Otherwise fall back to the DB, backfill disk,
    and stream the bytes. New titles therefore never 404 even if the disk sync
    lagged or failed.

    With ``?thumb=1`` the small ``{code}_thumb`` variant (JPEG, plus a WebP
    mirror generated by scripts/export_covers.py) is preferred; missing thumbs
    fall through to the full-size pipeline.
    """
    code_upper = code.upper()
    code_lower = code_upper.lower()

    # 0. Thumbnail requested and on disk: redirect to the small variant.
    if thumb:
        for thumb_ext in ("webp", "jpg"):
            thumb_name = f"{code_lower}_thumb.{thumb_ext}"
            if os.path.exists(os.path.join(IMAGES_DIR, "titles", code_lower, thumb_name)):
                return RedirectResponse(
                    url=f"/images/titles/{code_lower}/{thumb_name}",
                    status_code=307,
                    headers={"Cache-Control": "public, max-age=604800, immutable"},
                )

    # 1. Static file cache hit: let Caddy serve directly on the next request.
    static_path = f"/images/titles/{code_lower}/{code_lower}.jpg"
    disk_file = _cover_disk_path(code_upper)
    if os.path.exists(disk_file):
        return RedirectResponse(
            url=static_path,
            status_code=307,
            headers={"Cache-Control": "public, max-age=604800, immutable"},
        )

    # 2. In-memory LRU cache hit.
    cached = _get_cached_cover(code_upper)
    if cached:
        image_bytes, media_type = cached
        return Response(
            content=image_bytes,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=604800, immutable"},
        )

    # 3. Fall back to DB and backfill disk for future requests.
    result = await asyncio.to_thread(_read_cover_from_db, code_upper)
    if result:
        _set_cached_cover(code_upper, result)
        image_bytes, media_type = result
        return Response(
            content=image_bytes,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=604800, immutable"},
        )

    return JSONResponse(status_code=404, content={"detail": "Cover not found"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8765)
