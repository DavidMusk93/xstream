# Actor Deletion Design — Safe and Robust Data and Cache Cleanup

> **Note (2026-09-19):** storage migrated from DuckDB to PostgreSQL 18. Code samples below predate the migration — placeholders are now `%s`, connections come from the `core.db` pool (`_conn()`), and `gc_orphaned_torrents()` no longer takes a `db_path`. The flow and ordering guarantees are unchanged.

## 1. Problem Background

Deleting an actor (star) triggers changes across multiple data layers:

| Layer | Data | Location |
|---|---|---|
| Config | Star entries in `config.json` | File system |
| Database | `stars` / `titles` / `social_posts` | PostgreSQL `xstream` database |
| Cache | Downloaded torrent files (video + `.torrent`) | `cache/torrent/<hash>/` |
| Memory | Handles / trackers in `TorrentEngine.torrents` | Process memory |

**Historical bug**: The `delete_star` endpoint originally called `db.delete_star_by_code()` first, then queried `titles.magnet_hash` to clean up cache. Because the records were already deleted, `SELECT ... WHERE star_code = ?` always returned empty, leaving torrent files on disk as **orphan torrents**.

## 2. Safe Deletion Flow

The correct ordering guarantees that resource identifiers are collected **before** persistent data is removed:

1. Collect identifiers (magnet hashes, video paths)
2. Delete persistent data (`config.json`, database records)
3. Release external resources (disk cache, memory handles)

### 2.1 Flow Diagram

```
User calls DELETE /api/stars/{code}
        │
        ▼
┌─────────────────────────┐
│ 1. Remove star entry    │
│    from config.json     │
└─────────────────────────┘
        │
        ▼
┌─────────────────────────┐
│ 2. Query database for   │
│    all magnet hashes    │
│    belonging to star    │
└─────────────────────────┘
        │
        ▼
┌─────────────────────────┐
│ 3. Delete database      │
│    records (stars /     │
│    titles / social_posts│
└─────────────────────────┘
        │
        ▼
┌─────────────────────────┐
│ 4. Call engine.         │
│    remove_torrent()     │
│    for each hash        │
└─────────────────────────┘
        │
        ▼
┌─────────────────────────┐
│ 5. Invalidate stars     │
│    response cache       │
└─────────────────────────┘
```

### 2.2 Key Code Structure

```python
@router.delete("/{code}")
async def delete_star(code: str, request: Request) -> dict[str, Any]:
    # 1. Config layer removal
    config = _load_config()
    original_len = len(config.get("stars", []))
    config["stars"] = [s for s in config["stars"] if s.get("code") != code]
    if len(config["stars"]) == original_len:
        raise HTTPException(status_code=404, detail="Actor not found")
    _save_config(config)

    # 2. Collect magnet hashes BEFORE database deletion
    engine = request.app.state.engine
    magnet_hashes: list[str] = []
    try:
        conn = duckdb.connect(DB_PATH)
        try:
            rows = conn.execute("""
                SELECT magnet_hash
                FROM titles
                WHERE star_code = ? AND magnet_hash IS NOT NULL
            """, [code]).fetchall()
            magnet_hashes = [h for (h,) in rows if h]
        finally:
            conn.close()
    except Exception as e:
        log.warning(f"delete_star: failed to query magnet hashes for {code}: {e}")

    # 3. Database layer deletion
    from core import db
    deleted = db.delete_star_by_code(code)
    if not deleted:
        log.warning(f"star {code} removed from config but not found in db")

    # 4. Cache layer deletion (per-torrent try/except)
    for hash_str in magnet_hashes:
        try:
            await asyncio.to_thread(engine.remove_torrent, hash_str)
        except Exception as e:
            log.warning(f"delete_star: failed to remove torrent {hash_str[:12]}...: {e}")

    # 5. Cache invalidation
    invalidate_stars_cache()
    return {"code": code, "deleted": True}
```

## 3. Fault Tolerance and Idempotency

### 3.1 Per-Torrent Failure Isolation

`engine.remove_torrent()` may fail due to file locks or abnormal libtorrent handle states. The design requirements are:

- Wrap each call in its own `try/except` so one failure does not block cleanup of other torrents
- Log a warning for manual investigation
- Do **not** roll back database deletion because the actor record should still be removed

### 3.2 Repeated Deletion Safety

| Operation | Idempotency Guarantee |
|---|---|
| `engine.remove_torrent()` | Returns `False` if torrent is absent; does not raise |
| `db.delete_star_by_code()` | Uses `DELETE ... WHERE id = ?`; repeated execution is harmless |
| `config.json` filtering | List comprehension naturally deduplicates |

### 3.3 Database Transaction Boundary

`delete_star_by_code` executes all deletions inside a single connection:

```sql
DELETE FROM social_posts WHERE star_id = ?;
DELETE FROM titles WHERE star_id = ?;
DELETE FROM stars WHERE id = ?;
COMMIT;
```

The three statements are atomic. If the transaction fails, the database remains consistent and `delete_star` can be retried.

## 4. Orphan Torrent GC

Even with a correct deletion flow, orphan torrents can still appear:

- Backend crash during deletion
- A single `remove_torrent()` failure that is not retried
- Legacy bugs (e.g., the historical `IPVR-317` case)

### 4.1 Detection Logic

`TorrentEngine.gc_orphaned_torrents()` scans `cache/torrent/` and compares directory names against `titles.magnet_hash` in the database:

```python
def gc_orphaned_torrents(self, db_path: str) -> int:
    disk_hashes = {
        name for name in os.listdir(self.cache_dir)
        if len(name) == 40 and os.path.isdir(os.path.join(self.cache_dir, name))
    }
    conn = duckdb.connect(db_path)
    try:
        db_hashes = {
            h for (h,) in conn.execute(
                "SELECT DISTINCT magnet_hash FROM titles WHERE magnet_hash IS NOT NULL"
            ).fetchall() if h
        }
    finally:
        conn.close()

    orphaned = sorted(disk_hashes - db_hashes)
    removed = 0
    for hash_str in orphaned:
        # If loaded in engine, use standard removal to release handles;
        # otherwise delete the directory directly.
        ...
    return removed
```

### 4.2 Cleanup Strategy

1. If the torrent is loaded in `TorrentEngine`, call `remove_torrent(hash)` to release libtorrent file descriptors
2. If not loaded, delete `cache/torrent/<hash>/` directly
3. Log the count of cleaned directories

### 4.3 Relationship with `_enforce_cache_limit`

`TorrentEngine._enforce_cache_limit()` evicts torrents when cache exceeds the threshold, but it only iterates over `engine.torrents`. **Orphan torrents are not in `engine.torrents`, so cache eviction never cleans them.** This is why an independent GC mechanism is required.

## 5. Implementation Checklist

| Item | Status | Notes |
|---|---|---|
| Fix `delete_star` ordering bug | ✅ Done | Query magnet hashes before DB deletion |
| Startup orphan scan | ✅ Done | `_cleanup_orphaned()` runs at engine startup |
| Manual GC API | ✅ Done | `POST /api/cache/gc-orphans` triggers `gc_orphaned_torrents()` |
| Orphan count in metrics | ❌ Not implemented | `/api/cache/metrics` does not report orphans yet |
| Deletion audit log | ❌ Not implemented | No structured log of who deleted which actor |

## 6. Delete Replay (Recycle Bin)

`delete_star` snapshots the star into `deleted_stars` before removal.
Replay is the fourth homepage view mode — a `Replay` pill next to
Latest/Added/Liked in `StarSortToggle` (same pill language, with an
unrestored-count badge like Liked) — not a separate sheet or page section.
In replay mode the shelf area renders `DeletedStarsPanel.vue` instead of
the library shelves: snapshots deduplicated by canonical actress identity
(`core/db/deleted_stars.py`), each as a `StarCard` shelf in replay mode.
The same header carries everything: `replay-eyebrow` slot shows
`Deleted … · N titles · +N new`, `replay-actions` slot adds the
per-star sync refresh and a low-emphasis remove pill before StarCard's
restore button; unlike/aura/X are hidden. No second toolbar row exists and
rows use the library's `.star-section + .star-section` hairline/padding
spacing. Removing from history opens a `Sheet` confirm warning that the
record is permanent (cancel is the neutral button, delete stays muted).
The stat row follows the mode (Deleted / Titles then / Restored):

```text
list view                     detail view (per star)
---------                     ----------------------
GET /api/stars/deleted        GET /api/stars/deleted/{id}/works
  (one shared store:          sync-pull: fetch_star_page newest-first
   badge + stats + shelves     (sortby=created, <=1 page newest 24,
   via useDeletedReplay)       shared semaphore cap 4, 10-min cache)
cover: stored URL repaired    magnet: sync scoring, >=1080p policy
  at read time from local     cover: local export, else validated
  exports (_disk_cover_url:     /api/search/cover proxy, else NULL
  mid > thumb > plain .jpg,   is_new: release_date > deleted_at
  incl. merged sibling codes)   -> "NEW" badge + sync notice
stored-but-missing file ->    refresh=1 bypasses the 10-min cache
  cover_url = None               (panel sync button); restore re-follows
  (placeholder, never broken)    star_page_url via POST .../restore
```

Cover rules (the "images don't load" fix): a URL is only emitted when the
file exists on disk, or it goes through `proxied_cover()` which rejects
non-ijav hosts. Frontend `<img>` tags additionally fall back to the code
placeholder on `@error`, so a single 502 from the cover proxy never leaves
a permanent blank/broken cell.

### Replay lazy + efficiency model (2026-12-16)

Replay has 200+ deleted stars (vs ~30 library shelves), each shelf is a
heavy `StarCard`, and each works preview hits ijavtorrent. The first
implementation mounted every shelf with a full skeleton, fetched the
deleted list three times per entry (index + panel mount + @changed), and
each visible card pulled 3 ijav pages. Measured baseline -> current on a
390x844 mobile viewport (`scripts` probes, CPU throttled 4x):

| metric | before | after |
| --- | --- | --- |
| DOM nodes on entering Replay | 11,775 | ~490 |
| mount skeletons (animated nodes) | 5,425 | 0 (1 static CSS node/card) |
| first hero visible (default / 4x CPU) | 4.1s / 19.7s | ~0.5-0.8s / ~1.0-1.3s |
| scroll p50 frame (default / 4x) | 200ms / 1000ms | 17ms / 17-33ms |
| long tasks on enter (count / total) | 23 / 4.8s | 1-2 / <0.1s |
| long tasks during scroll (total) | 5.9s | 0 (default) / ~0.5s (4x) |
| /api/stars/deleted calls per entry | 3 | 1 (shared store) |
| works page fetches per preview | up to 3 | 1 (newest page) |

Rules to preserve this:

1. **One shared list state** — `useDeletedReplay` (Nuxt `useState`) feeds
   the toggle badge, stats and shelves; restore/dismiss mutate it in place.
2. **Virtualize rows** — every deleted star renders as a fixed-height empty
   wrapper (a single CSS surface, no inner DOM). IntersectionObservers keep
   `nearIds` (~600px) and `fetchNearIds` (~300px).
3. **Settle-then-mount** — a window `scroll` listener marks the gesture;
   while scrolling nothing mounts/unmounts and no works fetch is scheduled.
   180ms after the scroll stops, pending works are promoted, the visible
   window mounts and fetches start. Fast scroll-through never fires a
   request for cards that merely crossed the viewport.
4. **Bounded works preview** — backend fetches `IJAV_PREVIEW_MAX_PAGES = 1`
   (newest ~24 works; enough to flag `is_new`) under a process-wide
   `asyncio.Semaphore(4)`; the 10-minute URL cache still applies.
5. **Replay is a preview, not the library** — in `replay` mode StarCard
   skips per-cover canvas tint sampling (`getImageData`, tens of ms per
   card on mobile CPU), only prefetches the active hero (radius 0) instead
   of ±2 neighbours, and never falls back to `/api/cover/{code}` (preview
   works are not library rows). Palette aura remains. The preview also
   lifts the library's collection-category filters (VR, co-star/multi-star,
   gravure): every work of the deleted actress is shown as long as it has
   an eligible >=1080p magnet. Library sync applies the same rule after a
   restore: work categories are unrestricted, while the >=1080p magnet,
   cover, blacklist and attribution checks remain.
6. **Local cache + pre-render** — `useDeletedReplay` persists the deleted
   list (`xstream.replay.list.v1`) and up to 40 loaded works previews
   (`xstream.replay.works.v1`, 24h cap) in localStorage. A revisit hydrates
   immediately and revalidates stale-while-revalidate (works older than the
   backend's 10-min cache refresh silently while the card stays painted).
   After the list lands, the first two unrestored stars' works are
   prefetched on `requestIdleCallback` (and their first cover warmed), so
   entering Replay already has real StarCards. Unmounted/loading rows are a
   single static CSS-drawn card silhouette placeholder (no animated skeleton
   DOM) so the layout is pre-rendered without paying for 200 subtrees.
7. **Guard test** — `tests/test_mobile_ui_layout.py` asserts one list GET
   per entry, mounted shelving <= 12, panel DOM < 2500 nodes, bounded works
   requests, localStorage list/works cache keys, and that remove opens a
   confirm sheet whose Cancel preserves the row; the backend test locks
   preview page cap + semaphore + lifted category filters + >=1080p gate.

## 7. Related Files

| File | Responsibility |
|---|---|
| [`backend/routers/stars.py`](../../backend/routers/stars.py) | `delete_star` endpoint, delete-replay list/works/restore endpoints |
| [`core/db/deleted_stars.py`](../../core/db/deleted_stars.py) | Replay snapshots, actress deduplication/merging |
| [`frontend/components/star/DeletedStarsPanel.vue`](../../frontend/components/star/DeletedStarsPanel.vue) | Virtualized replay shelves (settle-then-mount, StarCard replay mode) |
| [`frontend/composables/useDeletedReplay.ts`](../../frontend/composables/useDeletedReplay.ts) | Shared deleted-star list state (badge + stats + shelves) |
| [`core/db/crud.py`](../../core/db/crud.py) | `delete_star_by_code` transaction |
| [`backend/services/torrent_engine.py`](../../backend/services/torrent_engine.py) | `remove_torrent`, `gc_orphaned_torrents`, `_enforce_cache_limit` |
| [`backend/routers/cache.py`](../../backend/routers/cache.py) | `POST /api/cache/gc-orphans` and metrics endpoints |

See also:
- [Tiered Cache](tiered-cache.md) — eviction policy details
- [Cache Architecture](cache-architecture.md) — cache lifecycle and best practices
