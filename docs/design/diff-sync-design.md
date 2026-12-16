# Diff-Sync Design — Incremental Actor Title Synchronization

## 1. Background and Problem

The legacy `sync_titles.py` performed a **full scrape** on every run:

1. **Playwright browser rendering**: Each star required opening Chromium, loading the page, and waiting for DOM
2. **Full cover download**: Existing covers were re-downloaded from DMM CDN / ijavtorrent
3. **Full database UPSERT**: All titles (new + existing) executed `INSERT ... ON CONFLICT DO UPDATE`

For a typical set of stars (~50–80 titles each):

| Stage | Legacy Cost |
|---|---|
| Playwright fetching | 30–60 s |
| Cover download (400+ images) | 10–20 s |
| Database write (400+ rows) | 2–5 s |
| **Total** | **45–90 s** |

First principle: **update as fast as possible**. Full scraping is not the answer.

## 2. Core Insights

1. **Hybrid source: ijavtorrent primary + sukebei RSS supplement**: ijavtorrent actress pages carry the rich metadata (retail dates, views, likes, `cover_url`, hhd800-tagged magnets) but the listing has been sparse/capped since the 2026-08 catalog loss. It is paginated (`?page=N`, ~20-24 cards/page) and the default order is arbitrary — reading page 1 only (the pre-2026-12 behaviour) hid most of every actress. Phase A now walks pages newest-first (`sortby=created`, `IJAV_SYNC_MAX_PAGES = 3`, stop when a page adds no unknown code); `scripts/backfill_ijav_catalog.py` walks deeper for the backlog. The sukebei.nyaa.si RSS search (`?page=rss&q={name}&s=id&o=desc`) corrects those gaps: structured XML, no browser required
2. **One RSS page covers diff-sync**: up to 75 items sorted by newest upload; parsing is fast (`xml.etree.ElementTree`, < 10 ms)
3. **New titles are rare**: Daily syncs usually add 0–5 titles
4. **Existing covers never change**: Re-downloading them is pure waste

## 3. Diff-Sync Algorithm

### Phase 0: Preload Local State

```sql
SELECT star_id, code FROM titles
```

- Loads into an in-memory `set[tuple[int, str]]` for O(1) lookups
- Implemented by `db.load_all_title_codes()`

### Pipeline Structure (since 2026-08-29)

Phases 1–3 run as a **per-star pipeline**, all stars overlapped: fetch → diff
→ covers → write. A star's cover download and DB write proceed while later
stars are still fetching, so cover/write time hides under fetch time:

```
star A:      fetch ── diff ── covers ── write
star B:        fetch ── diff ── covers ── write
star C:           fetch ── diff ── covers ── write
                  └─ global caps: ijav sem=8, rss sem=4, covers sem=16,
                     writes serialized by the DB write queue ─┘
```

> **Note (2026-09-19):** storage migrated from DuckDB to PostgreSQL 18. The serial write queue (`core/db/write_queue.py`) is kept for API compatibility, but the DuckDB single-writer lock constraint it solved no longer applies — PG handles concurrent writers natively.

### Phase 1: Incremental Page Fetching

**Replace Playwright with pure HTTP (`HttpxFetcher`)**

Per star, both sources are fetched concurrently (`fetch_star`):

- **ijavtorrent (primary)**: HTTP GET the actress page (`star_page_url`), parse cards with `IJavTorrentExtractor`. Integrity checks: closing `</html>` tag + non-zero parsed cards, retried up to `MAX_FETCH_ATTEMPTS = 3` times. There is no DB-count floor — listings are legitimately sparse since the catalog loss, so a low card count is not proof of a truncated transfer
- **sukebei RSS (supplement)**: HTTP GET the RSS search. All query variants per star (`sync_query`, `name`, `jp`) are fetched and **merged by code** — uploaders tag different spellings across torrents, so the first non-empty query is not enough (romaji-only results would miss titles tagged with just the Japanese name). Same-code candidates are deduped by magnet. Items not mentioning the star's name are dropped (RSS search is full-text and returns noise)
- **Merge** (`merge_sources`): ijavtorrent metadata wins (retail date, views, cover_url); magnet candidates are unioned (deduped by magnet); RSS-only codes are appended as corrections; `likes` = max of both
- **Attribution check** (`scrapers/v2/verify.py`): a work belongs to the synced star only with positive evidence — the ijavtorrent card's `/actress/` links must name her (page URL, exact match, or the same trailing actress id under another slug) or her alias. sukebei matching is full-text, so short names collide with namesakes (`Ichika` → Ichika Nagano / Ichika Hoshimiya / Ichika Sasa; `miru` → Miura Hamasaki). Phase A judges cards locally; phase B (and `sync_star`) look up only **link-less new** codes via ijavtorrent's by-code search. No card / fetch failure / no links = keep: a wrong drop permanently loses a real work. Rejections are logged with the actress names and the row is sealed in `title_blacklist` as `other_star`
- **No category restriction (2026-12-16)** — VR, co-star/omnibus (共演) and gravure works are valid library rows. `fetch_star` / phase A / phase B no longer call `drop_hidden`; every fetched work enters the diff and is gated only by the >=1080p magnet policy (sink), cover requirement, blacklist and positive star attribution (`scrapers/v2/verify.py`). `scrapers/v2/filters.py` remains for the search keyword filter (`backend/routers/search.py`) and its legacy rules (VR tags/prefixes, 共演/オムニバス keywords, cast-list patterns, other-roster-star mention); `scripts/drop_hidden_titles.py` and `scripts/cleanup_multi_star.py` are disabled (refuse to run) so they cannot delete valid rows. Existing libraries need a deep backfill (`scripts/backfill_ijav_catalog.py`, which walks full pages rather than stopping at already-known codes) to pull pre-existing VR/multi-star catalog works. Attribution rows: `scripts/verify_star_titles.py` (same oracle as the pipeline, dry-run by default)
- **HD selection parity**: `+++ [FHD]` uploads are flagged `is_hhd800` (the +1000 scoring bonus in `_score_magnet` makes them win), and VR resolution tags (`[8KVR]`/`[4KVR]`) score above plain 4K. Digit-led amateur codes (e.g. `229SCUTE-1575`) are recognized by `_CODE_RE`
- **>=1080p-only admission** (2026-12-10): the sink pool is restricted to candidates satisfying `TitleSyncSink._meets_min` (Rust `meets_min_resolution`): explicit sub-1080p tags (`720p`, `[HD]`, `[HD/720p]`) are always rejected; untagged candidates pass only from curated HD sources (`hhd800`/`4k688`/`+++`). Titles with no eligible candidate are skipped as `no_magnet`. The same predicate gates checker swaps, archive stalled-swaps, search magnet lists, and the missing-metadata backfill flag. Legacy rows: `scripts/enforce_min1080.py`
- **Degradation**: one source failing degrades the star to the other with a loud warning; the star fails only when BOTH fail
- Diff against the in-memory set; keep only **new titles**

**Rate limiting**: sukebei answers bursts with HTTP 429. RSS fetches are capped at `RSS_MAX_CONCURRENCY = 4` with `RSS_REQUEST_INTERVAL = 0.3 s` pacing; a 429 triggers a `RATE_LIMIT_RETRY_DELAY = 10 s` back-off.

**Field caveats for RSS-supplement titles** (codes that only sukebei returned):

- `release_date` is the torrent **upload date** (`pubDate`), not the retail release date (ijavtorrent and legacy rows keep retail dates; sorting still works)
- `views` is unavailable (`None`); `likes` = max `nyaa:downloads` among the title's torrents
- `cover_url` is unavailable; covers rely on the DMM CDN by-code fallback in `cover_utils.py` (`_dmm_candidate_urls`): physical `mono/movie/adult` ids (bare + `118` maker prefix, e.g. Prestige `118abf367`) and digital/VR `digital/video` ids with the number zero-padded to 5 digits plus maker prefixes (e.g. `sivr00490`, `1favr00002`, `13dsvr01669`). Unknown DMM ids redirect to a `now_printing.jpg` placeholder with HTTP 200 — the fallback detects it via the final URL and skips it.

**Why parse all titles?**

- 50-title HTML parsing is negligible (< 10 ms)
- The real bottleneck is network I/O and cover download
- Pages are not strictly ordered by date, so "stop at first existing" logic is unreliable

### Phase 2: Incremental Cover Download

Only download covers for new titles:

```python
cover_items = [(it.code, it.cover_url or "") for it in new_items]
cover_map = await download_covers_batch(
    cover_items, concurrency=COVER_DOWNLOAD_CONCURRENCY,  # 16
    sem=cover_sem, fetcher=fetcher,  # shared cap + shared HTTP client across stars
)
```

- Daily sync drops from 400+ covers to 0–5 covers
- Time drops from 10–20 s to **< 1 s**

**Existing cover protection**:

- `upsert_title` in `core/db/crud.py` preserves the existing cover when an update carries none
- `TitleSyncSink.write_batch` never touches `title_covers` in the `ON CONFLICT DO UPDATE`, so existing covers are never overwritten during incremental refresh
- The `ON CONFLICT DO UPDATE` carries `WHERE (titles.cols) IS DISTINCT FROM (EXCLUDED.cols)`: backfill candidates the source cannot fix (~200 of the 408 missing-metadata rows per run) arrive unchanged every sync and are now no-ops instead of full row rewrites. `updated` counts only rows whose metadata or cover actually changed; fresh covers for unchanged rows still land (their ids are looked up since `RETURNING` skips them)

### Phase 3: Incremental Database Write

Only INSERT new titles; skip existing ones entirely:

```python
# Old logic: all items UPSERT
# New logic: sink.write_batch(new_items, new_codes, cover_map)
```

- Daily writes drop from 400+ rows to 0–5 rows
- Time drops from 2–5 s to **< 50 ms**

## 4. Performance Expectations

| Stage | Full Sync | Diff-Sync | Speedup |
|---|---|---|---|
| Page fetching | 30–60 s (Playwright) | 2–5 s (HTTP) | **10–15×** |
| Cover download | 10–20 s (400+ covers) | < 1 s (0–5 covers) | **20×+** |
| Database write | 2–5 s (400+ rows) | < 50 ms (0–5 rows) | **50×+** |
| **Total** | **45–90 s** | **3–6 s** | **15–20×** |

## 5. Edge Cases

| Case | Handling |
|---|---|
| **First sync (empty database)** | `new_items = all_items`; degenerates to full sync, but HTTP is still ~10× faster than Playwright |
| **Large batch (> 20 new titles)** | `MAX_NEW_TITLES = 20` caps ingestion per star to avoid overwhelming the system |
| **Cover download failure / unusable cover** | `upsert_title` and `write_batch` preserve the existing cover on conflict; a **new** title without a usable cover is skipped entirely (stays "new", retries next sync). Covers taller than wide (`COVER_MAX_HW_RATIO = 1.0` in `sinks.py`) are vertical front-cover thumbnails — the blob is dropped and the title is treated as coverless |
| **Titles without any HD candidate** | `load_title_codes_missing_metadata` also flags titles whose `all_magnets` have no candidate satisfying the >=1080p policy (`meets_min_resolution`, e.g. synced from the narrow RSS window during the 2026-08 ijav outage), so the backfill path refreshes their magnets when a source lists them again. `[4K]`/VR/1080p tags and curated HD-source uploads count as HD — makers hhd800 never covers (FALENO/DAHLIA, VR) must not be re-backfilled forever |
| **Titles without a valid magnet** | `write_batch` skips items with no candidates whose btih hash extracts to 40 hex chars; such rows are never recorded (unplayable). `scripts/cleanup_bad_titles.py` applies the same rule offline to legacy rows |
| **Repeatedly sink-rejected titles** | Skips (`no_magnet` / `no_cover` / `bad_cover`) are upserted into `title_blacklist`; `_drop_blacklisted` filters them before the diff in later syncs so their covers are never re-downloaded. Entries older than 7 days get one retry pass; a successful write clears the entry (`clear_blacklist_entries`). `dead_magnet` entries (purged titles) retry after 30 days; `other_star` entries (another actress's work) never expire — attribution cannot change |
| **Catalog hidden behind page 1** | ijav's actress listing is paginated and default-ordered arbitrarily, so reading only `star_page_url` (no `?page=`) missed 3168 of 5016 codes across 83 stars. The first paginated run added 396 titles (1888 → 2291). Walk is newest-first with an incremental stop, capped at `IJAV_SYNC_MAX_PAGES`; page 1 keeps the strict retry/raise contract, later pages degrade gracefully |
| **Coverless rows served as broken images** | `/api/stars` lists every playable row, so a row with no `title_covers` blob and no exported JPEG makes the shelf hit `/api/cover/{code}` → 404. 71 rows were in that state (65 with no cover anywhere; 281 404s logged). The sink's cover requirement only checked `new_codes` — a snapshot from before phase A wrote — and phase B read `phase_a_covers` before the write succeeded, so a failed phase-A write let phase B insert coverless rows. `write_batch` now resolves every coverless row against stored blobs + exported files and drops the rest; `scripts/repair_missing_covers.py` fixes legacy rows |
| **Transient cover failure = 7-day exclusion** | a new title whose cover download failed was blacklisted `no_cover` for the same 7 days as a genuinely unusable magnet, so one CDN hiccup hid a playable release (NAAC-015 / MBRBN-054: live `[FHD]` magnet + cover, still skipped). The cover fetch now retries 3× and `no_cover`/`bad_cover` retry after 12h instead of 7 days (`load_blacklisted_codes(cover_retry_hours=12)`) |
| **0-item run mistaken for a soft block** | sukebei throttling looks exactly like "this star has no torrents": HTTP 200, well-formed `</rss>`, 0 `<item>`. With ~30 obscure names in the library, six 0-item responses in a row were routine, so the rate limiter doubled the global interval (1s → 30s) on genuine no-matches and logged "soft-block suspected" while the run crawled. `note_response()` now only *flags* the streak; `_probe_soft_block()` fetches a canary query (`SUKEBEI_CANARY_QUERY = "SSIS"`, always productively matching) and only a 0-item canary backs off. A healthy or inconclusive canary keeps the interval. Locked by `tests/test_diff_sync.py` |
| **Stars with persistently empty RSS results** | Obscure names sukebei doesn't have used to cost 3 retries × N query variants every sync and spam the error log. `NoRssResultsError` (a distinct `IncompletePageError` subclass) is counted into `star_rss_state`; after 3 consecutive empty syncs phase B skips the star for 7 days (`load_rss_suppressed_stars`), and any non-empty result resets the streak (`clear_rss_empty`) |
| **HTTP interception / Cloudflare** | No automatic fallback; both sources use `HttpxFetcher` (pure HTTP) |
| **Add star** | `POST /api/stars/add` takes an ijavtorrent actress page URL, parses name/code from the page, then background-syncs via the same hybrid pipeline (`sync_star`) |
| **Star fetch failure** | A star fails only when ijavtorrent AND sukebei both fail (`fetch_star` raises); one source down degrades to the other with a loud warning. `run()` collects per-star failures in `{"results", "failed"}`; if **every** star fails, `run()` raises `RuntimeError` so the web UI reports a sync error instead of a fake "0 new titles / All caught up" success |
| **Truncated/empty response** | ijavtorrent pages must end with `</html>` and parse ≥1 card; RSS bodies must end with `</rss>` and parse as XML. Violations are retried up to `MAX_FETCH_ATTEMPTS = 3` times (backoff `FETCH_RETRY_DELAYS = (1s, 2s)`, `RATE_LIMIT_RETRY_DELAY = 10s` after HTTP 429). An RSS search where every query variant (`sync_query`, `name`, `jp` — all fetched and merged) yields zero usable items raises `IncompletePageError` — never a fake "no new titles" |
| **Star not searchable under its display name** | Uploaders may tag a different name spelling than `config.json`'s `name` (e.g. 美ノ瀬すずめ → 美乃すずめ, Komatsu Sora → 小松空, Itsuki Yukimura → series code `229SCUTE`). Set `sync_query` to the spelling sukebei actually uses; without it the star loses the RSS supplement (degraded warning each sync) but ijavtorrent still covers her |
| **Magnet row style semicolon** | Since 2026-10 the magnet `<tr>` is `style="vertical-align: middle;"` (trailing semicolon). `_extract_magnets` accepts that and the older form without it. A miss parses every card as magnet-less; the sink then blacklists the code as `no_magnet` for 7 days |

## 6. Implementation Plan

| Step | File | Status |
|---|---|---|
| Replace `PlaywrightFetcher` with `HttpxFetcher` | `scrapers/v2/tasks/sync_titles.py` | ✅ Done |
| Cover download only for `new_items` | `scrapers/v2/tasks/sync_titles.py` | ✅ Done |
| Preserve existing cover in UPSERT | `core/db/crud.py` + `scrapers/v2/sinks.py` | ✅ Done |
| Add `tests/test_diff_sync.py` | `tests/test_diff_sync.py` | ✅ Done |
| HTTP vs Playwright benchmark | — | ❌ Not implemented |

## 7. Related Files

| File | Responsibility |
|---|---|
| [`scrapers/v2/tasks/sync_titles.py`](../../scrapers/v2/tasks/sync_titles.py) | Main diff-sync orchestration (`run`, `sync_star`, `fetch_star` hybrid merge) |
| [`scrapers/v2/fetchers.py`](../../scrapers/v2/fetchers.py) | `HttpxFetcher` implementation |
| [`scrapers/v2/extractors.py`](../../scrapers/v2/extractors.py) | `IJavTorrentExtractor` (actress pages, primary source) + `SukebeiRssExtractor` (RSS/XML, supplement) |
| [`scrapers/v2/sinks.py`](../../scrapers/v2/sinks.py) | `TitleSyncSink.write_batch` (batch UPSERT) |
| [`core/db/crud.py`](../../core/db/crud.py) | `load_all_title_codes`, `upsert_title` |
| [`tests/test_diff_sync.py`](../../tests/test_diff_sync.py) | Diff logic regression tests |

See also:
- [Cache Architecture](cache-architecture.md) — data ingestion pipeline
- [Tiered Cache](tiered-cache.md) — storage and eviction policy
