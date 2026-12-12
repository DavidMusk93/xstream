from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from core import get_logger
from core.events import get_bus

log = get_logger("bt-client")

_client: httpx.AsyncClient | None = None
_watchers: dict[str, asyncio.Task[None]] = {}
_active_streams: int = 0
_broadcaster_task: asyncio.Task[None] | None = None
_l3_sweeper_task: asyncio.Task[None] | None = None
_l3_sweep_wakeup: asyncio.Event | None = None
_archived_submitted: set[str] = set()
_l3_confirmed: set[str] = set()
_submitted_jobs: dict[str, tuple[str, str]] = {}  # hash -> (job_id, node_id)
_retry_counts: dict[str, int] = {}  # hash -> failed attempts count
_retry_not_before: dict[str, float] = {}  # hash -> unix epoch timestamp for exponential cooldown
_archive_state_loaded: bool = False
_disk_alert_sent_at: dict[str, float] = {}  # node_id -> unix epoch of last low-disk Telegram alert
_tiers_cache: tuple[float, dict[str, Any]] | None = None
_TIERS_CACHE_TTL = 10.0


def get_base_url() -> str | None:
    """Return configured xstream_bt base URL (e.g. http://127.0.0.1:8766), or None if disabled."""
    raw = os.environ.get("XSTREAM_BT_URL", "").strip().rstrip("/")
    return raw or None


def get_omesh_url() -> str | None:
    """Return configured omesh CDN/edge URL (e.g. http://127.0.0.1:8767), or None if disabled."""
    raw = os.environ.get("XSTREAM_OMESH_URL", "").strip().rstrip("/")
    return raw or None


def get_omesh_token() -> str | None:
    """Return Bearer token for omesh requests (XSTREAM_OMESH_TOKEN or OMESH_TOKEN)."""
    raw = (
        os.environ.get("XSTREAM_OMESH_TOKEN", "").strip()
        or os.environ.get("OMESH_TOKEN", "").strip()
    )
    return raw or None


def _omesh_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(extra or {})
    tok = get_omesh_token()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


async def submit_archive_job(hash_str: str) -> bool:
    """Ask omesh to lossless-faststart and archive a completed torrent to ostore (deduped)."""
    omesh = get_omesh_url()
    if not omesh:
        return False
    h = hash_str.strip().lower()
    if not h or h in _archived_submitted:
        return False
    _archived_submitted.add(h)
    try:
        resp = await _get_client().post(
            f"{omesh}/mesh/jobs",
            json={"kind": "faststart_archive", "hash": h, "target": "local"},
            headers=_omesh_headers(),
            timeout=5.0,
        )
        if resp.status_code < 400:
            log.info(f"omesh faststart_archive queued for {h[:12]}...")
            return True
        _archived_submitted.discard(h)
        log.warning(f"omesh archive rejected for {h[:12]}: {resp.status_code}")
    except Exception as exc:
        _archived_submitted.discard(h)
        log.debug(f"omesh archive submit failed for {h[:12]}: {exc}")
    return False


async def submit_bt_archive_job(hash_str: str, magnet: str) -> bool:
    """Ask omesh to offline-download, faststart-remux, and archive a liked magnet to ostore L3."""
    omesh = get_omesh_url()
    if not omesh:
        return False
    h = hash_str.strip().lower()
    if not h or not magnet or h in _archived_submitted:
        return False
    _archived_submitted.add(h)
    try:
        resp = await _get_client().post(
            f"{omesh}/mesh/jobs",
            json={"kind": "bt_archive", "hash": h, "magnet": magnet, "target": "auto"},
            headers=_omesh_headers(),
            timeout=5.0,
        )
        if resp.status_code < 400:
            try:
                rec = resp.json()
                job_id = str(rec.get("id") or "")
                node_id = str(rec.get("node_id") or "")
                if job_id:
                    _submitted_jobs[h] = (job_id, node_id)
            except Exception:
                pass
            log.info(f"omesh bt_archive queued (target=auto) for {h[:12]}...")
            return True
        _archived_submitted.discard(h)
        log.warning(f"omesh bt_archive rejected for {h[:12]}: {resp.status_code}")
    except Exception as exc:
        _archived_submitted.discard(h)
        log.debug(f"omesh bt_archive submit failed for {h[:12]}: {exc}")
    return False


def is_enabled() -> bool:
    """Return True when the Rust xstream_bt daemon is enabled via XSTREAM_BT_URL."""
    return get_base_url() is not None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        # Streaming Range requests may wait for remote BitTorrent peers to deliver
        # requested pieces, so use a generous read timeout while keeping connect fast.
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=120.0, write=10.0, pool=10.0),
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=16),
        )
    return _client


async def close_client() -> None:
    """Shut down background watchers, broadcaster, L3 sweeper, and close the shared HTTP client."""
    global _broadcaster_task, _l3_sweeper_task, _client
    for task in (_broadcaster_task, _l3_sweeper_task):
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _broadcaster_task = None
    _l3_sweeper_task = None
    for task in list(_watchers.values()):
        task.cancel()
    _watchers.clear()
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


def start_progress_broadcaster() -> None:
    """Broadcast live torrent.progress for all active xstream_bt downloads while SSE clients exist."""
    global _broadcaster_task
    if not is_enabled():
        return
    if _broadcaster_task is not None and not _broadcaster_task.done():
        return

    async def _loop() -> None:
        last_states: dict[str, str] = {}
        try:
            while True:
                await asyncio.sleep(2.0)
                bus = get_bus()
                if bus.subscriber_count() <= 0:
                    continue
                base = get_base_url()
                if not base:
                    continue
                try:
                    resp = await _get_client().get(f"{base}/api/cache", timeout=5.0)
                except Exception:
                    continue
                if resp.status_code != 200:
                    continue
                items = resp.json().get("items") or []
                for item in items:
                    h = str(item.get("hash") or "").lower()
                    if not h:
                        continue
                    state = str(item.get("state") or "")
                    prev = last_states.get(h)
                    last_states[h] = state
                    # Avoid duplicating hashes already watched by per-hash _watch_hash
                    if h in _watchers:
                        continue
                    if state == "downloading" or (prev == "downloading" and state != prev):
                        await bus.publish("torrent.progress", item)
        except asyncio.CancelledError:
            pass

    try:
        _broadcaster_task = asyncio.create_task(_loop(), name="bt-progress-broadcaster")
    except RuntimeError:
        pass


_L3_JOB_DISK_BYTES = 15 * 1024 * 1024 * 1024  # 15 GiB per concurrent bt_archive job
_L3_LOW_DISK_ALERT_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB alert threshold
_L3_DISK_ALERT_COOLDOWN_SECS = 6 * 3600.0
_L3_MAX_PEER_ACTIVE_JOBS = 2
_L3_MAX_DISPATCH_PER_SWEEP = 3
_L3_MAX_RETRIES = 3
_L3_COOLDOWN_SECS = (0.0, 300.0, 900.0, 3600.0, 14400.0)  # 0s, 5m, 15m, 1h, 4h cap


async def _hydrate_archive_state_once() -> None:
    """Hydrate in-memory L3 archive sets and retry backoffs from PostgreSQL once."""
    global _archive_state_loaded
    if _archive_state_loaded:
        return
    _archive_state_loaded = True
    try:
        from core.db.archive_state import load_archive_states
        from core.db.write_queue import db_read

        states = await db_read(load_archive_states)
        for h, st in states.items():
            if st["status"] == "archived":
                _l3_confirmed.add(h)
                _archived_submitted.add(h)
            elif st["status"] == "exhausted":
                _retry_counts[h] = max(st["retry_count"], _L3_MAX_RETRIES)
            else:
                if st["retry_count"] > 0:
                    _retry_counts[h] = st["retry_count"]
                if st["next_retry_at"] > 0:
                    _retry_not_before[h] = st["next_retry_at"]
    except Exception as exc:
        log.debug(f"archive_state hydration skipped: {exc}")


async def _persist_archive_state(
    magnet_hash: str,
    status: str,
    *,
    last_node: str | None = None,
    last_job_id: str | None = None,
    last_error: str | None = None,
    retry_count: int = 0,
    next_retry_at: float = 0.0,
) -> None:
    """Best-effort async persistence of L3 archive state via db_write."""
    try:
        from core.db.archive_state import upsert_archive_state
        from core.db.write_queue import db_write

        await db_write(
            upsert_archive_state,
            magnet_hash,
            status,
            last_node=last_node,
            last_job_id=last_job_id,
            last_error=last_error,
            retry_count=retry_count,
            next_retry_at=next_retry_at,
        )
    except Exception as exc:
        log.debug(f"archive_state persist skipped for {magnet_hash[:12]}: {exc}")


def _maybe_alert_low_disk(node_id: str, free_bytes: int) -> None:
    """Emit a rate-limited Telegram alert when a healthy worker drops below 5 GiB free."""
    if free_bytes >= _L3_LOW_DISK_ALERT_BYTES or not node_id:
        return
    now = time.time()
    if now - _disk_alert_sent_at.get(node_id, 0.0) < _L3_DISK_ALERT_COOLDOWN_SECS:
        return
    _disk_alert_sent_at[node_id] = now
    try:
        from backend.services import notify

        notify.enqueue(
            f"[xstream] Low disk on {node_id}: {_fmt_bytes(free_bytes)} free (< 5 GiB)",
            event="disk.low",
        )
    except Exception:
        pass


async def _idle_archive_slots(omesh: str) -> tuple[int, dict[str, str]]:
    """Return (available_slots, node_id->base_url map) using disk- and load-aware capacity."""
    if _active_streams > 0:
        return 0, {}
    client = _get_client()
    headers = _omesh_headers()
    slots = 0
    node_urls: dict[str, str] = {}

    try:
        resp = await client.get(f"{omesh}/mesh/nodes", headers=headers, timeout=5.0)
        if resp.status_code != 200:
            return 0, {}
        payload = resp.json()
        node_id = str(payload.get("node_id") or "")
        if node_id:
            node_urls[node_id] = omesh
        peers = payload.get("peers") or []
    except Exception as exc:
        log.debug(f"Idle L3 sweeper /mesh/nodes check failed: {exc}")
        return 0, {}

    for peer in peers:
        pid = str(peer.get("id") or "")
        purl = str(peer.get("url") or "").rstrip("/")
        if pid and purl:
            node_urls[pid] = purl
        if peer.get("healthy") and peer.get("bt_enabled"):
            free_bytes = int(peer.get("free_disk_bytes") or 0)
            _maybe_alert_low_disk(pid, free_bytes)
            max_for_disk = min(_L3_MAX_PEER_ACTIVE_JOBS, free_bytes // _L3_JOB_DISK_BYTES)
            active = int(peer.get("active_jobs") or 0)
            if active < max_for_disk:
                slots += max_for_disk - active

    # Local cc node can also run bt_archive when xstream_bt is enabled and disk has headroom.
    if is_enabled():
        try:
            st = os.statvfs("/")
            local_free = st.f_bavail * st.f_frsize
            max_local = min(_L3_MAX_PEER_ACTIVE_JOBS, local_free // _L3_JOB_DISK_BYTES)
            if max_local > 0:
                jobs_resp = await client.get(f"{omesh}/mesh/jobs", headers=headers, timeout=5.0)
                if jobs_resp.status_code == 200:
                    jobs = jobs_resp.json() or []
                    local_active = sum(
                        1
                        for j in jobs
                        if (not node_id or j.get("node_id") == node_id)
                        and j.get("state") in ("queued", "running")
                    )
                    if local_active < max_local:
                        slots += max_local - local_active
        except Exception as exc:
            log.debug(f"Idle L3 sweeper local /mesh/jobs check failed: {exc}")

    return min(slots, _L3_MAX_DISPATCH_PER_SWEEP), node_urls


async def _check_failed_submitted_job(
    client: httpx.AsyncClient,
    omesh: str,
    headers: dict[str, str],
    node_urls: dict[str, str],
    h: str,
) -> bool:
    """If a previously submitted job failed or vanished (404), clear it for retry (up to _L3_MAX_RETRIES)."""
    entry = _submitted_jobs.get(h)
    if not entry:
        return False
    job_id, node_id = entry
    target_url = node_urls.get(node_id) or omesh
    try:
        resp = await client.get(f"{target_url}/mesh/jobs/{job_id}", headers=headers, timeout=5.0)
    except Exception:
        return False
    state = ""
    detail = ""
    if resp.status_code == 200:
        try:
            body = resp.json()
            state = str(body.get("state") or "")
            detail = str(body.get("detail") or "")
        except Exception:
            state = ""
    if resp.status_code == 404 or state == "failed":
        retries = _retry_counts.get(h, 0) + 1
        _retry_counts[h] = retries
        exhausted = retries >= _L3_MAX_RETRIES
        # First retry is immediate (e.g. switch node); subsequent retries use exponential
        # cooldown (5m -> 15m -> 1h -> 4h) persisted as epoch seconds so restarts keep backoff.
        cooldown = 0.0 if exhausted else _L3_COOLDOWN_SECS[min(retries - 1, len(_L3_COOLDOWN_SECS) - 1)]
        next_retry_ts = 0.0 if exhausted else (time.time() + cooldown)
        _retry_not_before[h] = next_retry_ts
        _submitted_jobs.pop(h, None)
        _archived_submitted.discard(h)
        err_msg = detail or ("job lost (404)" if resp.status_code == 404 else "failed")
        await _persist_archive_state(
            h,
            "exhausted" if exhausted else "failed",
            last_node=node_id,
            last_job_id=job_id,
            last_error=err_msg[:300],
            retry_count=retries,
            next_retry_at=next_retry_ts,
        )
        if exhausted:
            log.warning(
                f"Idle L3 sweeper exhausted retries for {h[:12]}... after {retries} attempts "
                f"(last job {job_id}); stopping automatic retries"
            )
        else:
            log.warning(
                f"Idle L3 sweeper detected failed/lost job {job_id} for {h[:12]}... "
                f"(attempt {retries}/{_L3_MAX_RETRIES}, next retry in {int(cooldown)}s)"
            )
        # Auto-swap to an alternate HD magnet in all_magnets after >=2 zero-byte / metadata failures.
        is_zero_stall = (
            "stalled for 300s at 0/" in detail
            or "stalled for 180s at 0/" in detail
            or "timed out waiting for metadata" in detail
        )
        if retries >= 2 and is_zero_stall:
            try:
                from core.db.archive_state import swap_stalled_liked_magnet
                from core.db.write_queue import db_write

                swapped = await db_write(swap_stalled_liked_magnet, h)
                if swapped:
                    code, new_h, _new_mag = swapped
                    log.info(
                        f"Auto-swapped stalled liked title {code} from {h[:12]} to HD alternate {new_h[:12]}"
                    )
                    # Unpin and remove the old stalled hash from local L1 xstream_bt so it
                    # does not linger as an orphan initializing/pinned torrent.
                    if is_enabled():
                        try:
                            await set_pin(h, pinned=False)
                            await cache_delete(h)
                        except HTTPException as exc:
                            if exc.status_code != 404:
                                log.debug(f"L1 cleanup after auto-swap failed for {h[:12]}: {exc}")
                        except Exception as exc:
                            log.debug(f"L1 cleanup after auto-swap failed for {h[:12]}: {exc}")
            except Exception as exc:
                log.debug(f"Auto-swap skipped for {h[:12]}: {exc}")
        return (not exhausted) and (cooldown == 0.0)
    return False


async def reclaim_l1_if_archived(hash_str: str) -> bool:
    """Unpin and delete a torrent from local cc xstream_bt L1 cache once archived in ostore L3."""
    base = get_base_url()
    h = hash_str.strip().lower()
    if not base or not h or h in _watchers:
        return False
    client = _get_client()
    try:
        st = await client.get(f"{base}/torrent/status/{h}", timeout=3.0)
        if st.status_code != 200:
            return False
        await client.delete(f"{base}/api/cache/pin/{h}", timeout=5.0)
        del_resp = await client.delete(f"{base}/api/cache/{h}", timeout=15.0)
        if del_resp.status_code < 400:
            log.info(f"Reclaimed local L1 BT cache for L3-archived {h[:12]}...")
            return True
    except Exception as exc:
        log.debug(f"L1 reclaim skipped for {h[:12]}: {exc}")
    return False


async def run_liked_l3_sweep_once(
    fetch_liked_fn: Callable[[], list[tuple[str | None, str | None]]],
) -> str | None:
    """Reclaim L1 caches for L3-archived liked titles, retry failed jobs, and dispatch idle slots."""
    omesh = get_omesh_url()
    if not omesh:
        return None
    await _hydrate_archive_state_once()
    remaining_slots, node_urls = await _idle_archive_slots(omesh)

    from core.db.write_queue import db_read

    rows = await db_read(fetch_liked_fn)
    client = _get_client()
    headers = _omesh_headers()
    first_dispatched: str | None = None

    for magnet, hash_str in rows:
        h = (hash_str or "").strip().lower()
        if not h or h in _l3_confirmed:
            continue
        try:
            chk = await client.get(f"{omesh}/api/check/{h}", headers=headers, timeout=5.0)
            if chk.status_code == 200 and chk.json().get("source") == "ostore":
                await reclaim_l1_if_archived(h)
                _l3_confirmed.add(h)
                _archived_submitted.add(h)
                _submitted_jobs.pop(h, None)
                await _persist_archive_state(h, "archived", retry_count=0, next_retry_at=0.0)
                continue
        except Exception as exc:
            log.debug(f"Idle L3 sweeper check failed for {h[:12]}: {exc}")
            continue

        if h in _archived_submitted:
            await _check_failed_submitted_job(client, omesh, headers, node_urls, h)

        if (
            remaining_slots > 0
            and h not in _archived_submitted
            and _retry_counts.get(h, 0) < _L3_MAX_RETRIES
            and time.time() >= _retry_not_before.get(h, 0.0)
        ):
            raw_magnet = (magnet or "").strip() or f"magnet:?xt=urn:btih:{h}"
            if await submit_bt_archive_job(h, raw_magnet):
                jid, nid = _submitted_jobs.get(h, ("", ""))
                await _persist_archive_state(
                    h,
                    "running",
                    last_node=nid or None,
                    last_job_id=jid or None,
                    retry_count=_retry_counts.get(h, 0),
                    next_retry_at=_retry_not_before.get(h, 0.0),
                )
                log.info(f"Idle L3 sweeper queued liked title {h[:12]}... for bt_archive")
                if first_dispatched is None:
                    first_dispatched = h
                remaining_slots -= 1
    return first_dispatched


def trigger_l3_sweep_now() -> None:
    """Wake the load-aware L3 sweeper immediately (non-blocking, coalesced)."""
    if _l3_sweep_wakeup is not None:
        _l3_sweep_wakeup.set()


def start_liked_l3_sweeper(
    fetch_liked_fn: Callable[[], list[tuple[str | None, str | None]]],
    *,
    initial_delay: float = 30.0,
    interval: float = 120.0,
) -> None:
    """Start periodic idle background archival of user-liked titles to ostore L3."""
    global _l3_sweeper_task, _l3_sweep_wakeup
    if not get_omesh_url():
        return
    if _l3_sweeper_task is not None and not _l3_sweeper_task.done():
        return
    _l3_sweep_wakeup = asyncio.Event()

    async def _loop() -> None:
        try:
            await asyncio.sleep(initial_delay)
            while True:
                if _l3_sweep_wakeup is not None:
                    _l3_sweep_wakeup.clear()
                try:
                    await run_liked_l3_sweep_once(fetch_liked_fn)
                except Exception as exc:
                    log.warning(f"Idle L3 sweeper cycle failed: {exc}")
                if _l3_sweep_wakeup is not None:
                    try:
                        await asyncio.wait_for(_l3_sweep_wakeup.wait(), timeout=interval)
                        # Small debounce so rapid burst likes coalesce into one load-aware sweep.
                        await asyncio.sleep(2.0)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(interval)
        except asyncio.CancelledError:
            pass

    try:
        _l3_sweeper_task = asyncio.create_task(_loop(), name="bt-liked-l3-sweeper")
    except RuntimeError:
        pass


def _watch_hash(hash_str: str) -> None:
    """Start a lightweight SSE status publisher for an active torrent hash."""
    h = hash_str.lower()
    existing = _watchers.get(h)
    if existing is not None and not existing.done():
        return

    async def _run() -> None:
        base = get_base_url()
        if not base:
            return
        head_emitted = False
        consecutive_errors = 0
        try:
            while True:
                await asyncio.sleep(1.0 if not head_emitted else 1.5)
                try:
                    resp = await _get_client().get(f"{base}/torrent/status/{h}", timeout=5.0)
                    consecutive_errors = 0
                except Exception:
                    consecutive_errors += 1
                    if consecutive_errors >= 15:
                        break
                    continue
                if resp.status_code != 200:
                    break
                data = resp.json()
                bus = get_bus()
                await bus.publish("torrent.progress", data)
                if data.get("head_ready") and not head_emitted:
                    head_emitted = True
                    await bus.publish("torrent.head_ready", {"hash": h})
                state = data.get("state")
                if state in ("paused", "finished", "error"):
                    await bus.publish(
                        "torrent.status",
                        {"hash": h, "state": state, "ready": data.get("ready", False)},
                    )
                    if state == "finished" and data.get("pinned"):
                        asyncio.create_task(submit_archive_job(h))
                    break
        except asyncio.CancelledError:
            pass
        finally:
            _watchers.pop(h, None)

    try:
        _watchers[h] = asyncio.create_task(_run(), name=f"bt-watch:{h[:12]}")
    except RuntimeError:
        pass


def _stop_watch(hash_str: str) -> None:
    task = _watchers.pop(hash_str.lower(), None)
    if task is not None and not task.done():
        task.cancel()


async def _fanout_bt(payload: dict[str, Any]) -> None:
    """Best-effort fan-out of BT add/seek/pause/delete to omesh peer workers."""
    omesh = get_omesh_url()
    if not omesh:
        return
    try:
        await _get_client().post(
            f"{omesh}/mesh/bt/fanout",
            json=payload,
            headers=_omesh_headers(),
            timeout=3.0,
        )
    except Exception as exc:
        log.debug(f"omesh bt fanout skipped ({payload.get('action')}): {exc}")


async def add_torrent(magnet: str, *, prefetch: bool = False) -> dict[str, Any]:
    """Forward POST /torrent/add to xstream_bt and start SSE progress watch."""
    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().post(
            f"{base}/torrent/add",
            json={"magnet": magnet, "prefetch": prefetch},
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt add_torrent failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code >= 400:
        detail = resp.json().get("detail", "add_torrent failed") if resp.headers.get("content-type", "").startswith("application/json") else resp.text
        raise HTTPException(status_code=resp.status_code, detail=detail)
    data = resp.json()
    if not prefetch and data.get("hash"):
        asyncio.create_task(
            _fanout_bt({"action": "add", "hash": data["hash"], "magnet": magnet})
        )
        _watch_hash(data["hash"])
        if data.get("ready"):
            # Only emit head_ready immediately if the torrent already has head data;
            # otherwise the watcher emits it as soon as xstream_bt reports head_ready.
            try:
                st = await get_status(data["hash"])
                if st.get("head_ready"):
                    await get_bus().publish("torrent.head_ready", {"hash": data["hash"]})
            except Exception:
                pass
    return data


async def get_status(hash_str: str) -> dict[str, Any]:
    """Forward GET /torrent/status/{hash} to xstream_bt."""
    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().get(f"{base}/torrent/status/{hash_str}", timeout=5.0)
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt status failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="Not found")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


async def check_stream(hash_str: str) -> JSONResponse:
    """Forward GET /api/check/{hash} to omesh (if enabled) with automatic xstream_bt fallback."""
    omesh = get_omesh_url()
    if omesh:
        try:
            resp = await _get_client().get(
                f"{omesh}/api/check/{hash_str}",
                headers=_omesh_headers(),
                timeout=3.0,
            )
            if resp.status_code == 200:
                return JSONResponse(
                    content=resp.json(),
                    headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
                )
        except httpx.HTTPError as exc:
            log.debug(f"omesh check fallback to xstream_bt: {exc}")

    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().get(f"{base}/api/check/{hash_str}", timeout=5.0)
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt check failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return JSONResponse(
        content=resp.json(),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


async def control_action(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Forward /torrent/{pause,resume,seek,progress} to xstream_bt."""
    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().post(f"{base}/torrent/{action}", json=payload, timeout=10.0)
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt {action} failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code >= 400:
        detail = resp.json().get("detail", f"{action} failed") if resp.headers.get("content-type", "").startswith("application/json") else resp.text
        raise HTTPException(status_code=resp.status_code, detail=detail)
    h = payload.get("hash", "")
    if h:
        if action == "resume":
            _watch_hash(h)
        elif action == "pause":
            _stop_watch(h)
            asyncio.create_task(_fanout_bt({"action": "pause", "hash": h}))
        elif action == "seek":
            asyncio.create_task(
                _fanout_bt({
                    "action": "seek",
                    "hash": h,
                    "time": float(payload.get("time") or 0.0),
                    "duration": float(payload.get("duration") or 0.0),
                })
            )
        elif action == "progress":
            asyncio.create_task(
                _fanout_bt({
                    "action": "seek",
                    "hash": h,
                    "time": float(payload.get("time") or 0.0),
                    "duration": float(payload.get("duration") or 0.0),
                    "stagger_secs": 45.0,
                })
            )
    return resp.json()


async def _wait_disconnect(request: Request) -> None:
    """Resolve as soon as the downstream client disconnects."""
    while True:
        if await request.is_disconnected():
            return
        await asyncio.sleep(0.05)


async def stream_video(request: Request, hash_str: str) -> Response:
    """Stream GET /stream/{hash} directly from xstream_bt without buffering.

    Actively watches downstream client disconnect both while awaiting upstream
    headers and while streaming chunks so fast-scrub Range cancellations drop
    the upstream librqbit FileStream immediately instead of starving new seeks.
    """
    base = get_base_url()
    assert base is not None
    omesh = get_omesh_url()
    stream_base = omesh or base
    req_headers: dict[str, str] = {}
    range_hdr = request.headers.get("Range")
    if range_hdr:
        req_headers["Range"] = range_hdr
    upstream_headers = _omesh_headers(req_headers) if omesh else req_headers

    client = _get_client()
    req = client.build_request("GET", f"{stream_base}/stream/{hash_str}", headers=upstream_headers)

    send_task = asyncio.create_task(client.send(req, stream=True))
    disc_task = asyncio.create_task(_wait_disconnect(request))
    try:
        done, pending = await asyncio.wait(
            {send_task, disc_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for p in pending:
            p.cancel()
        if disc_task in done and send_task not in done:
            try:
                await send_task
            except (asyncio.CancelledError, Exception):
                pass
            return Response(status_code=499)
        upstream = send_task.result()
    except httpx.HTTPError as exc:
        if stream_base != base:
            log.warning(f"omesh stream failed ({exc}), falling back to xstream_bt")
            try:
                fallback_req = client.build_request("GET", f"{base}/stream/{hash_str}", headers=req_headers)
                upstream = await client.send(fallback_req, stream=True)
            except httpx.HTTPError as fb_exc:
                log.error(f"xstream_bt stream fallback failed: {fb_exc}")
                raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
        else:
            log.error(f"xstream_bt stream failed: {exc}")
            raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")

    out_headers: dict[str, str] = {}
    for key in ("content-type", "content-length", "content-range", "accept-ranges", "x-omesh-source"):
        val = upstream.headers.get(key)
        if val is not None:
            out_headers[key] = val

    if upstream.status_code >= 400:
        body = await upstream.aread()
        await upstream.aclose()
        return Response(content=body, status_code=upstream.status_code, headers=out_headers)

    async def _iter_chunks():
        global _active_streams
        _active_streams += 1
        it = upstream.aiter_bytes(chunk_size=65_536).__aiter__()
        disc = asyncio.create_task(_wait_disconnect(request))
        try:
            while True:
                next_chunk = asyncio.create_task(it.__anext__())
                done, _ = await asyncio.wait(
                    {next_chunk, disc},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if disc in done:
                    next_chunk.cancel()
                    try:
                        await next_chunk
                    except (asyncio.CancelledError, StopAsyncIteration, Exception):
                        pass
                    break
                try:
                    chunk = next_chunk.result()
                except StopAsyncIteration:
                    break
                yield chunk
        except (asyncio.CancelledError, httpx.HTTPError):
            pass
        finally:
            _active_streams = max(0, _active_streams - 1)
            if not disc.done():
                disc.cancel()
            await upstream.aclose()

    return StreamingResponse(
        _iter_chunks(),
        status_code=upstream.status_code,
        headers=out_headers,
    )


async def cache_list() -> dict[str, Any]:
    """Forward GET /api/cache to xstream_bt."""
    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().get(f"{base}/api/cache", timeout=10.0)
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt cache_list failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


async def cache_metrics() -> dict[str, Any]:
    """Forward GET /api/cache/metrics to xstream_bt."""
    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().get(f"{base}/api/cache/metrics", timeout=10.0)
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt cache_metrics failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


async def cache_delete(hash_str: str) -> dict[str, Any]:
    """Forward DELETE /api/cache/{hash} to xstream_bt.

    Idempotent by contract: a hash the daemon no longer serves (404, or its
    librqbit handle outlived the internal torrent row and DELETE answers 500
    ``delete failed: no such torrent in db``) is reported as
    ``already_absent`` instead of raising. Callers purge whole libraries
    (actor deletion), where one stale hash used to surface as a per-hash
    warning avalanche in the router log.
    """
    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().delete(f"{base}/api/cache/{hash_str}", timeout=15.0)
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt cache_delete failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code == 404:
        return {"hash": hash_str, "deleted": False, "already_absent": True}
    if resp.status_code >= 400:
        if "no such torrent" in resp.text:
            return {"hash": hash_str, "deleted": False, "already_absent": True}
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    _stop_watch(hash_str)
    asyncio.create_task(_fanout_bt({"action": "delete", "hash": hash_str}))
    return resp.json()


async def cache_evict() -> dict[str, Any]:
    """Forward POST /api/cache/evict to xstream_bt."""
    base = get_base_url()
    assert base is not None
    try:
        resp = await _get_client().post(f"{base}/api/cache/evict", timeout=30.0)
    except httpx.HTTPError as exc:
        log.error(f"xstream_bt cache_evict failed: {exc}")
        raise HTTPException(status_code=503, detail="BitTorrent daemon unavailable")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return resp.json()


async def set_pin(hash_str: str, *, pinned: bool) -> None:
    """Sync liked/pinned protection state for a torrent hash to xstream_bt (best-effort)."""
    base = get_base_url()
    if not base or not hash_str:
        return
    try:
        method = "POST" if pinned else "DELETE"
        await _get_client().request(method, f"{base}/api/cache/pin/{hash_str}", timeout=5.0)
    except Exception as exc:
        log.warning(f"xstream_bt pin sync failed for {hash_str[:12]}: {exc}")


def _forget_l3_memory(h: str) -> None:
    """Remove a hash from in-memory L3 archive tracking sets and invalidate tiers cache."""
    global _tiers_cache
    _l3_confirmed.discard(h)
    _archived_submitted.discard(h)
    _submitted_jobs.pop(h, None)
    _retry_counts.pop(h, None)
    _retry_not_before.pop(h, None)
    _tiers_cache = None


async def delete_ostore_media(hash_str: str) -> bool:
    """Delete xstream/media/<hash>.mp4 from ostore (L2 local + L3 Google Drive).

    Returns True if an object was deleted, False if not present (404) or unconfigured.
    """
    h = hash_str.strip().lower()
    if not h:
        return False
    ostore_url = os.environ.get("OSTORE_URL", "http://127.0.0.1:8781").strip().rstrip("/")
    ostore_tok = os.environ.get("OSTORE_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {ostore_tok}"} if ostore_tok else {}
    deleted = False
    try:
        resp = await _get_client().delete(
            f"{ostore_url}/api/files/xstream/media/{h}.mp4",
            headers=headers,
            timeout=30.0,
        )
        if resp.status_code < 300:
            deleted = True
            log.info(f"Deleted ostore/L3 media xstream/media/{h[:12]}....mp4")
        elif resp.status_code != 404:
            log.warning(
                f"ostore delete xstream/media/{h[:12]}....mp4 returned {resp.status_code}: {resp.text[:200]}"
            )
    except Exception as exc:
        log.warning(f"ostore delete failed for {h[:12]}: {exc}")
    _forget_l3_memory(h)
    return deleted


async def purge_hash(hash_str: str) -> dict[str, Any]:
    """Purge a torrent hash across L1 (xstream_bt) and L2/L3 (ostore/GDrive).

    ``l1_already_absent`` reports hashes the daemon no longer serves: the
    requested end state (gone) already holds, so bulk callers do not count it
    as a failure.
    """
    h = hash_str.strip().lower()
    if not h:
        return {"l1_deleted": False, "l1_already_absent": False, "l3_deleted": False}
    l1_deleted = False
    l1_already_absent = False
    if is_enabled():
        await set_pin(h, pinned=False)
        try:
            res = await cache_delete(h)
            l1_already_absent = bool(res.get("already_absent"))
            l1_deleted = not l1_already_absent
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            l1_already_absent = True
    l3_deleted = await delete_ostore_media(h)
    return {"l1_deleted": l1_deleted, "l1_already_absent": l1_already_absent, "l3_deleted": l3_deleted}


def _fetch_all_title_hashes_sync() -> set[str]:
    from core.db.connection import _conn as _db_conn

    conn = _db_conn()
    try:
        rows = conn.execute(
            "SELECT DISTINCT LOWER(magnet_hash) FROM titles "
            "WHERE magnet_hash IS NOT NULL AND magnet_hash <> ''"
        ).fetchall()
        return {str(r[0]).strip().lower() for r in rows if r and r[0]}
    finally:
        conn.close()


async def gc_orphaned_caches() -> dict[str, Any]:
    """Reconcile L1 (xstream_bt), L2/L3 (ostore), and archive_state against DB titles."""
    from core.db.archive_state import delete_archive_states, list_orphan_archive_states
    from core.db.write_queue import db_read, db_write

    db_hashes = await db_read(_fetch_all_title_hashes_sync)
    l1_removed = 0
    l3_removed = 0
    archive_state_removed = 0

    # 1. Remove L1 xstream_bt torrents not present in DB titles (skipping active watchers).
    if is_enabled():
        try:
            cl = await cache_list()
            for item in cl.get("items") or []:
                h = str(item.get("hash") or "").strip().lower()
                if not h or h in db_hashes or h in _watchers:
                    continue
                await set_pin(h, pinned=False)
                try:
                    await cache_delete(h)
                    l1_removed += 1
                    log.info(f"gc_orphaned_caches: removed L1 orphan {h[:12]}...")
                except HTTPException as exc:
                    if exc.status_code != 404:
                        log.warning(f"gc_orphaned_caches: L1 delete failed for {h[:12]}: {exc}")
        except Exception as exc:
            log.warning(f"gc_orphaned_caches: L1 scan failed: {exc}")

    # 2. Remove orphan archive_state rows and any corresponding L2/L3 ostore media files.
    try:
        orphan_rows = await db_read(list_orphan_archive_states)
        orphan_hashes: list[str] = []
        for h, status in orphan_rows:
            orphan_hashes.append(h)
            if status in ("archived", "running"):
                if await delete_ostore_media(h):
                    l3_removed += 1
            else:
                _forget_l3_memory(h)
        if orphan_hashes:
            archive_state_removed = await db_write(delete_archive_states, orphan_hashes)
    except Exception as exc:
        log.warning(f"gc_orphaned_caches: archive_state/L3 cleanup failed: {exc}")

    return {
        "l1_removed": l1_removed,
        "l3_removed": l3_removed,
        "archive_state_removed": archive_state_removed,
        "removed": l1_removed + l3_removed + archive_state_removed,
    }


def _fmt_bytes(num: int) -> str:
    n = float(max(0, num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            return f"{n:.2f} {unit}" if unit in ("GB", "TB") else f"{n:.0f} {unit}"
        n /= 1024.0
    return f"{n:.2f} TB"


def _fetch_liked_hashes_sync() -> list[str]:
    from core.db.connection import _conn as _db_conn

    conn = _db_conn()
    try:
        rows = conn.execute(
            "SELECT magnet_hash FROM titles WHERE user_liked = 1 AND magnet_hash IS NOT NULL AND magnet_hash <> ''"
        ).fetchall()
        return [str(r[0]).strip().lower() for r in rows if r and r[0]]
    finally:
        conn.close()


async def _ensure_l3_confirmed_populated() -> set[str]:
    """Populate _l3_confirmed from omesh /api/check if empty (e.g. right after restart)."""
    if _l3_confirmed:
        return set(_l3_confirmed)
    omesh = get_omesh_url()
    if not omesh:
        return set()
    try:
        from core.db.write_queue import db_read

        liked_hashes = await db_read(_fetch_liked_hashes_sync)
    except Exception:
        return set()
    if not liked_hashes:
        return set()

    client = _get_client()
    headers = _omesh_headers()
    sem = asyncio.Semaphore(8)

    async def _probe(h: str) -> None:
        async with sem:
            try:
                r = await client.get(f"{omesh}/api/check/{h}", headers=headers, timeout=3.0)
                if r.status_code == 200 and r.json().get("source") == "ostore":
                    _l3_confirmed.add(h)
                    _archived_submitted.add(h)
            except Exception:
                pass

    await asyncio.gather(*(_probe(h) for h in liked_hashes))
    return set(_l3_confirmed)


async def get_cache_tiers(*, force: bool = False) -> dict[str, Any]:
    """Aggregate L1/L2/L3 storage, per-node cluster health, and live L3 archive job queue."""
    global _tiers_cache
    now = time.monotonic()
    if not force and _tiers_cache is not None and (now - _tiers_cache[0]) < _TIERS_CACHE_TTL:
        return _tiers_cache[1]

    client = _get_client()

    # 1. L1 local xstream_bt metrics + hashes + live download throughput
    l1_used = 0
    l1_max = 0
    l1_active = 0
    l1_total = 0
    l1_down_bps = 0
    l1_hashes: list[str] = []
    if is_enabled():
        try:
            m = await cache_metrics()
            l1_used = int(m.get("used_bytes") or 0)
            l1_max = int(m.get("max_bytes") or 0)
            l1_total = int(m.get("total") or 0)
        except Exception:
            pass
        try:
            cl = await cache_list()
            for it in cl.get("items") or []:
                h = str(it.get("hash") or "").strip().lower()
                if h and int(it.get("local_size") or 0) > 0:
                    l1_hashes.append(h)
                if it.get("state") == "downloading":
                    l1_active += 1
                    l1_down_bps += int(it.get("download_rate") or 0)
        except Exception:
            pass

    # 2. L2 / L3 via ostore /api/cluster/nodes
    ostore_url = os.environ.get("OSTORE_URL", "http://127.0.0.1:8781").strip().rstrip("/")
    ostore_tok = os.environ.get("OSTORE_TOKEN", "").strip()
    ostore_headers = {"Authorization": f"Bearer {ostore_tok}"} if ostore_tok else {}

    l2_total = 0
    l2_free = 0
    l3_healthy = False
    l3_total = 0
    l3_avail = 0
    l3_rtt_ms: int | None = None
    try:
        r = await client.get(f"{ostore_url}/api/cluster/nodes", headers=ostore_headers, timeout=4.0)
        if r.status_code == 200:
            for node in r.json().get("nodes") or []:
                if node.get("is_local"):
                    l2_total = int(node.get("disk_total_bytes") or 0)
                    l2_free = int(node.get("disk_available_bytes") or 0)
                elif node.get("node_type") == "gdrive" or node.get("id") == "gdrive":
                    l3_healthy = bool(node.get("healthy"))
                    l3_total = int(node.get("disk_total_bytes") or 0)
                    l3_avail = int(node.get("disk_available_bytes") or 0)
                    l3_rtt_ms = node.get("rtt_ms")
    except Exception as exc:
        log.debug(f"ostore /api/cluster/nodes probe failed: {exc}")

    # 3. Cluster BT workers + live archive job queue across cc + peers
    nodes_out: list[dict[str, Any]] = []
    archive_jobs: list[dict[str, Any]] = []
    omesh = get_omesh_url()
    if omesh:
        oheaders = _omesh_headers()
        worker_specs: list[dict[str, Any]] = []
        try:
            nr = await client.get(f"{omesh}/mesh/nodes", headers=oheaders, timeout=3.0)
            if nr.status_code == 200:
                np = nr.json()
                local_id = str(np.get("node_id") or "cc")
                local_free = l2_free
                if local_free == 0:
                    try:
                        st = os.statvfs("/")
                        local_free = st.f_bavail * st.f_frsize
                    except Exception:
                        pass
                worker_specs.append({
                    "id": local_id,
                    "url": omesh,
                    "healthy": True,
                    "rtt_ms": 0,
                    "free_disk_bytes": local_free,
                })
                for p in np.get("peers") or []:
                    worker_specs.append({
                        "id": str(p.get("id") or ""),
                        "url": str(p.get("url") or "").rstrip("/"),
                        "healthy": bool(p.get("healthy")),
                        "rtt_ms": p.get("rtt_ms"),
                        "free_disk_bytes": int(p.get("free_disk_bytes") or 0),
                    })
        except Exception as exc:
            log.debug(f"omesh /mesh/nodes probe failed: {exc}")

        async def _fetch_node_jobs(spec: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            nid = spec["id"]
            nurl = spec["url"]
            free_b = int(spec["free_disk_bytes"] or 0)
            max_jobs = min(_L3_MAX_PEER_ACTIVE_JOBS, free_b // _L3_JOB_DISK_BYTES)
            running_n = 0
            queued_n = 0
            done_n = 0
            failed_n = 0
            jobs_for_node: list[dict[str, Any]] = []
            if spec["healthy"] and nurl:
                try:
                    jr = await client.get(f"{nurl}/mesh/jobs", headers=oheaders, timeout=3.0)
                    if jr.status_code == 200:
                        for j in jr.json() or []:
                            if j.get("node_id") != nid:
                                continue
                            st_str = str(j.get("state") or "")
                            if st_str == "running":
                                running_n += 1
                            elif st_str == "queued":
                                queued_n += 1
                            elif st_str == "done":
                                done_n += 1
                            elif st_str == "failed":
                                failed_n += 1
                            if st_str in ("running", "queued", "failed"):
                                jobs_for_node.append({
                                    "id": str(j.get("id") or ""),
                                    "hash": str(j.get("hash") or "").lower(),
                                    "node_id": nid,
                                    "state": st_str,
                                    "detail": str(j.get("detail") or ""),
                                    "updated_at": int(j.get("updated_at") or 0),
                                })
                except Exception:
                    pass
            return (
                {
                    "id": nid,
                    "role": "bt-worker",
                    "healthy": spec["healthy"],
                    "rtt_ms": spec["rtt_ms"],
                    "free_disk_bytes": free_b,
                    "free_disk_human": _fmt_bytes(free_b),
                    "running_jobs": running_n,
                    "queued_jobs": queued_n,
                    "max_jobs": max_jobs,
                    "done_jobs": done_n,
                    "failed_jobs": failed_n,
                },
                jobs_for_node,
            )

        if worker_specs:
            gathered = await asyncio.gather(*(_fetch_node_jobs(s) for s in worker_specs))
            for node_info, njobs in gathered:
                nodes_out.append(node_info)
                archive_jobs.extend(njobs)

    nodes_out.append({
        "id": "gdrive",
        "role": "l3-cloud",
        "healthy": l3_healthy,
        "rtt_ms": l3_rtt_ms,
        "free_disk_bytes": l3_avail,
        "free_disk_human": _fmt_bytes(l3_avail),
        "total_disk_bytes": l3_total,
        "total_disk_human": _fmt_bytes(l3_total),
    })

    # Sort archive jobs: running first, then queued, then recent failed (cap at 30)
    state_rank = {"running": 0, "queued": 1, "failed": 2}
    archive_jobs.sort(key=lambda j: (state_rank.get(j["state"], 9), -j["updated_at"]))
    archive_jobs = archive_jobs[:30]

    l3_hashes = sorted(await _ensure_l3_confirmed_populated())
    l3_set = set(l3_hashes)
    try:
        from core.db.write_queue import db_read

        liked_hashes_all = await db_read(_fetch_liked_hashes_sync)
        total_liked = len(liked_hashes_all)
        exhausted_total = sum(
            1
            for h in liked_hashes_all
            if h not in l3_set and _retry_counts.get(h, 0) >= _L3_MAX_RETRIES
        )
    except Exception:
        total_liked = len(l3_hashes)
        exhausted_total = 0

    running_total = sum(1 for j in archive_jobs if j["state"] == "running")
    queued_total = sum(1 for j in archive_jobs if j["state"] == "queued")
    failed_total = sum(1 for j in archive_jobs if j["state"] == "failed")
    pending_total = max(0, total_liked - len(l3_hashes) - running_total - queued_total - exhausted_total)

    l3_used = max(0, l3_total - l3_avail)
    l2_used = max(0, l2_total - l2_free)

    result: dict[str, Any] = {
        "l1": {
            "used_bytes": l1_used,
            "used_human": _fmt_bytes(l1_used),
            "max_bytes": l1_max,
            "max_human": _fmt_bytes(l1_max),
            "active": l1_active,
            "total": l1_total,
            "download_rate_bps": l1_down_bps,
            "hashes": l1_hashes,
        },
        "l2": {
            "used_bytes": l2_used,
            "used_human": _fmt_bytes(l2_used),
            "available_bytes": l2_free,
            "available_human": _fmt_bytes(l2_free),
            "total_bytes": l2_total,
            "total_human": _fmt_bytes(l2_total),
        },
        "l3": {
            "healthy": l3_healthy,
            "used_bytes": l3_used,
            "used_human": _fmt_bytes(l3_used),
            "available_bytes": l3_avail,
            "available_human": _fmt_bytes(l3_avail),
            "total_bytes": l3_total,
            "total_human": _fmt_bytes(l3_total),
            "archived_count": len(l3_hashes),
            "hashes": l3_hashes,
        },
        "nodes": nodes_out,
        "archive": {
            "total_liked": total_liked,
            "archived": len(l3_hashes),
            "running": running_total,
            "queued": queued_total,
            "pending": pending_total,
            "failed": failed_total,
            "jobs": archive_jobs,
        },
    }
    _tiers_cache = (now, result)
    return result
