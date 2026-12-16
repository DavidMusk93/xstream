# AGENTS.md — xstream Developer Guide

Entry point for AI coding assistants. Read this file fully; it is short on
purpose. Detail lives in `docs/` — follow the pointers before editing an area.

---

## 1. Project Overview

**xstream** (`/root/xstream/`) is a BitTorrent-based local video
streaming system (personal title tracking + stream-while-downloading player).
All code lives at the project root
(`Project_Soul_Anchor/`, mentioned in old READMEs, does not exist).

### Tech Stack

| Layer | Technology | Notes |
|---|---|---|
| Backend | Python 3.11+, FastAPI + uvicorn | port 8765 |
| BitTorrent | libtorrent 2.0.x | sparse files, piece download |
| Database | PostgreSQL 18, psycopg3 + pool | DSN from `XSTREAM_PG_DSN` (`/etc/xstream.env`); DBs `xstream` + `xstream_test` |
| Frontend | Nuxt 3.16+ / Vue 3.5+, TS + Tailwind + Pinia | port 3000, `@vite-pwa/nuxt` |
| Scraping | httpx + Playwright + selectolax | `scrapers/v2/` pipeline; Playwright only as fallback |
| Deploy | systemd + Caddy | Caddy auto-provisions Let's Encrypt TLS |
| Package Mgmt | `uv` (Python) / `npm` (Node) | |

> **libtorrent is NOT in `pyproject.toml`/`uv.lock`.** After `uv sync` on a
> fresh machine: `uv pip install libtorrent`.

---

## 2. Load-Bearing Rules

Do not violate these; each is locked by regression tests. Rationale and full
detail: `docs/design/architecture-decisions.md`.

- **Disk is the single source of truth** for piece state, never libtorrent's in-memory view.
- **On-demand download discipline (不看不下、看哪下哪)**: add = paused + all-zero priorities; play/seek raises priorities only inside the window; `set_sequential_download(True)` is never allowed.
- **`close_redundant_connections=False`** — libtorrent's default peer-drop on finished↔downloading flips kills streaming.
- **Bootstrap-first verification + fast-resume snapshots** — never blindly recheck finished torrents.
- **All DB access via the psycopg pool** (`core/db/connection.py`); all writes via `core/db/write_queue.py` (`db_write`); async reads via `db_read`, never the write queue; async route code never calls the DB synchronously (`tests/test_no_blocking_db_in_handlers.py`). Schema and access rules: `docs/design/database.md`.
- **Auth on every API router** except `/api/auth` and `/api/test` (`Depends(require_auth)`).
- **SSE push, no frontend polling timers** (`core/events.py` + `useEventSource.ts`).
- **ijavtorrent actress listings are paginated** (`?page=N`) and default-ordered arbitrarily — never read a single page. `fetch_star_page` walks newest-first (`sortby=created`) with an incremental stop and `IJAV_SYNC_MAX_PAGES` cap; page 1 only (the old behaviour) hid 63% of the catalog. Deep backlog: `scripts/backfill_ijav_catalog.py`.
- **Checklist before adding a filter that blacklists a title**: `title_blacklist` decides what sync never re-downloads. Transient conditions (`no_cover` from a failed CDN fetch) retry in 12h; only permanent ones (`other_star`) are forever, and magnet reasons keep 7 days.
- **Only >=1080p magnets enter the DB**: explicit `720p`/`[HD]` tags are rejected and untagged magnets pass only from curated HD sources (`meets_min_resolution` in `rust/xstream_core/src/scoring.rs`, enforced at the sink, checker swaps, archive swaps, and search lists; legacy rows via `scripts/enforce_min1080.py`).
- **Work categories are unrestricted** — VR, co-star/omnibus and gravure works are valid library rows (the old collection-stage category filter is lifted; it remains only in search keyword results via `scrapers/v2/filters.py`). Every title still needs an eligible >=1080p magnet (sink-enforced) and **must be attributable to its star** (`scrapers/v2/verify.py`: ijavtorrent's actress links, positive evidence only) — sukebei's full-text name search otherwise imports namesakes. **Unplayable titles (dead magnet / no magnet) are never served** by `/api/stars` and are purged 7 days after `dead_since`; liked rows stay visible and are never purged.
- **Frontend images keep natural aspect ratio** — never `object-cover` (see `docs/design/ui-design.md`).
- **`/api/stars` ships info-hashes, never magnet URIs** — each title carries `btih`; the copy-magnet button resolves the full URI via `GET /api/stars/titles/{code}/magnet`. Full magnets were 1.4MB of a 2.5MB payload that grew with the library (`tests/test_stars_magnet_payload.py`).
- **Never store a title without a cover** (blob or exported file): `/api/stars` lists it and the frontend falls back to `/api/cover/{code}`, which 404s. `TitleSyncSink.write_batch` enforces this for every row; `scripts/repair_missing_covers.py` repairs legacy rows.
- **Covers are served as WebP when the mirror exists** (`{code}_mid.webp` / `{code}_thumb.webp`, `scripts/export_covers.py`); JPEG stays for old clients. Cover images are the largest part of a cold home load.
- **`titles.star_id` is a foreign key (ON DELETE CASCADE)** — a title cannot outlive its star. `sinks.write_batch` skips a star that vanished mid-sync instead of writing orphans; the TTL purge then can never crash on `title_blacklist`'s FK.

---

## 3. Core Components

| Component | File | Responsibility |
|---|---|---|
| `xstream_bt` (Rust) | `rust/xstream_bt/` + `backend/services/bt_client.py` | Production BitTorrent HTTP Range streaming daemon (`librqbit 9.1` + `axum 0.8`, systemd `xstream-bt.service` on `:8766`, enabled via `XSTREAM_BT_URL`); native `AsyncRead + AsyncSeek` `FileStream` |
| `TorrentEngine` | `backend/services/torrent_engine.py` | Legacy libtorrent session, cache mgmt, tiered eviction, orphan GC (fallback when `XSTREAM_BT_URL` unset) |
| `PieceStateTracker` | `backend/services/piece_tracker.py` | 3×int bitmap piece state machine |
| `video_stream` | `backend/services/video_stream.py` | Range streaming, hole detection, seek priority |
| Routers | `backend/routers/` | `stream.py` (`/stream`, `/api/check`), `torrents.py`, `stars.py` (incl. `/deleted` replay & async restore), `comments.py` (`/api/comments` danmaku + SSE), `cache.py`, `sync.py` (in-process sync + 4h scheduler), `track.py` (behavior 埋点), `auth.py`, `log.py`, `events.py` (SSE), `magnets.py`, `notify.py` (Telegram hooks), `search.py`, `social.py` (X inject), `test_helper.py` (debug, no auth) |
| `search_router` | `backend/routers/search.py` | `/api/search?q=` — ijavtorrent (`?searchTerm=`; the old `?s=` returns the homepage since 2026-09) + sukebei fallback, sync-consistent filtering; items carry `magnets[]` sorted by `TitleSyncSink._score_magnet` (reuse it, never re-rank by hand), `in_library` + `followed`/`code` enrichment; remote covers are proxied through `GET /api/search/cover?u=` (disk cache `images/search/` → 307 `/images/search/<file>`, ijav hosts only) — never hotlink the CDN; name queries also hit ijav's live `/actresses?searchTerm=` directory search (`parse_actress_directory` in extractors.py) so an actress is followable even with zero video hits — and a thin name-query result set falls back to her own listing page; offline fallback: local index `data/actress_index.json` (mtime-cached, rebuilt weekly-ish by `scripts/build_actress_index.py`); follow reuses `POST /api/stars/add` (`normalize_actress_url` accepts trailing slash / http / www. / scheme-less forms, dedupe by actress id — see `docs/design/search-and-follow.md`) |
| `EventBus` | `core/events.py` | In-process pub/sub for SSE; optional Telegram via `services/notify/` + `tools/tg-lint` |
| X inject | `backend/services/x_inject.py` + `routers/social.py` | Star ↔ X account + newest 5 posts, and **pornographic creators** (owner's adult X follows, not library stars; `body_creators` tables, 10 posts each, batch inject; follow list `meta/x-pornographic-creators.txt` on ostore), injected by an agent/owner (HTML / text / JSON) — never the X API; `POST /api/social/x`, `GET /api/social/x/pending`, `POST|GET /api/social/x/creators`, `DELETE /api/social/x/creators/{handle}`; images cached locally (`services/x_media.py`, `GET /api/social/x/media/{file}` → `images/x/`); shown in `XSocialOverlay` (header X button, `All / Stars / Porn creators`; creators scope grouped by account), never in the waterfall (see `docs/design/x-inject.md`) |
| `MagnetChecker` | `backend/services/magnet_checker.py` | Dead-magnet detection, auto-swap, TTL purge of unplayable rows; `/api/stars` never returns dead/magnetless titles (liked excepted) (see `docs/design/magnet-check.md`) |
| `play_router` | `backend/routers/play.py` | `/api/play/direct` arbitrary-magnet play (`.adhoc` disk marker protects non-DB caches from orphan GC), `/api/play/recent`, `/api/files/config` ostore credential handout (see `docs/design/ostore-integration.md`) |
| File vault | `backend/routers/files_vault.py` + `file_vault` PG table | Per-path encrypt metadata + password hash; browser encrypts to ostore (`docs/design/file-vault.md`) |
| ostore (separate repo) | `/root/ostore` (github.com/DavidMusk93/ostore) | Rust/axum object storage on :8781, bound dir `data/videos`; `/ostore/*` via Caddy; resumable SSE (`?since=`/`Last-Event-ID`) + webhook object events; Prometheus `GET /api/metrics`; `/files` 网盘页 + `useOstore.ts` call it directly for list/upload/play, but live updates come via `services/ostore_bridge.py` → `files.changed`/`files.resync` on `/api/events` (never a page-owned ostore EventSource) |
| Scraper pipeline | `scrapers/v2/` | `tasks/sync_titles.py`: sources → fetchers → extractors → sinks (see `docs/design/diff-sync-design.md`) |

Track events (`/api/track`): `star_view`, `hero_step` (hero cover paint_ms / cache_hit / src_tier — see `docs/analysis/hero-step-perf.md`), `play`, `play_ready`, `play_timeout`,
`play_error`, `play_watch`, `copy_magnet` (meta.source: hero/search),
`like`/`unlike`, `add_star` (meta.source: home/search), `delete_star`, `search`,
`x_inject`, `play_direct`, `files_upload`, `files_delete`, `files_play` (any file preview; meta.kind).

---

## 4. Directory Map

```
backend/      FastAPI: main.py, routers/, services/, models/, bench/, regression/
core/         logger.py, log_viewer.py, events.py, db/ (connection, schema, crud, write_queue)
frontend/     Nuxt: pages/, components/{cache,star,ui,video}/, composables/,
              middleware/auth.global.ts, types/api.ts, assets/css/main.css
scrapers/v2/  cli, pipeline, schemas, sources, fetchers, extractors, sinks,
              filters.py, cover_utils, tasks/sync_titles.py
tests/        pytest regression suite + fixtures/ (local BT seed)
scripts/      ops scripts (run.sh, export_covers.py, check_magnets.py, cleanup_*)
deploy/       systemd units (xstream-backend / xstream-frontend)
docs/         design/ ops/ analysis/ skill/ — index: docs/README.md
config.json   actor list (personal, git-ignored, never commit)
```

Root-level oddities: `package.json` is vestigial (frontend deps live in
`frontend/package.json`); `_test_ddg.py` is an ad-hoc smoke script, not tests.

---

## 5. Build & Run

```bash
# Install (PostgreSQL 18 + role xstream + DBs xstream/xstream_test are prerequisites)
uv sync && uv pip install libtorrent
git submodule update --init tools/tg-lint   # Telegram HTML formatter (cargo build --release)
cd frontend && npm install

# Dev: one-click (backend :8765 --reload + Nuxt dev :3000 HMR)
./scripts/run.sh

# Production: build, then restart both services
cd frontend && npm run build
systemctl restart xstream-backend xstream-frontend
```

Caddy / ports / logging / ops commands: `docs/ops/runbook.md`.

**Preview frontend changes with `scripts/preview_frontend.sh start`** (isolated
build on :3100) — never `npm run build` just to test: it rewrites the
`.output` that production serves, breaking the live site until a restart.

**Restart both services after any code change** — uvicorn has no hot reload in
production; the frontend needs `npm run build` + restart.

---

## 6. Code Style

- **Every Python file starts with** `from __future__ import annotations`; 3.11+ annotation syntax (`str | None`).
- **Rust code (incremental migration)**: follow the vendored [BeautifulRust](https://github.com/morganlinton/BeautifulRust) Agent Skills in `.agents/skills/rust-{best-practices,review,port}/` and enforce `rust/clippy.toml` + `rust/lints.toml` (`cargo clippy --all-targets --all-features -- -D warnings`). Always port original tests first (`rust-port`). See `docs/design/rust-migration.md`.
- **Formal verification (state machines, schedulers, protocols)**: follow `.agents/skills/formal-verification/SKILL.md` — extract pure algebraic state machines, prove Safety/Liveness invariants via `stateright` / `proptest` (Rust) or `fast-check` (TS), and lock incident counterexample traces.
- Names in English; **comments and docstrings in English**; f-strings.
- SQL: **never** concatenate user input; `%s` placeholders; column identifiers whitelist-validated; JSONB via `psycopg.types.json.Jsonb`.
- Match the surrounding file's conventions; no unsolicited comments/docs files.
- **Git**: one change, one commit; commit right after verification and `git push` (remote is the backup); update docs in the same commit as the code. Format:
  ```
  <type>: <short subject>  (<= 50 chars)

  <long details>  (why + what, wrap at 72 chars)
  ```

---

## 7. Tests

```bash
./scripts/verify_delivery.sh                # mandatory 4-gate delivery harness (backend contracts + Vitest + 390x844 Playwright + live health)
uv run python -m pytest tests/ -v            # all
uv run python -m pytest tests/<file> -v      # single
```

- Tests auto-skip when real cache files, local seeds, or `xstream_test` are unavailable — they do not fail.
- DB-backed tests need `XSTREAM_PG_DSN` in the environment (the `pg_test_db` fixture repoints it at `xstream_test`; load it via `set -a; . /etc/xstream.env; set +a`).
- `tests/conftest.py` points `LOG_DIR` at `/tmp/xstream-test-logs-*`, so test runs never pollute the production `logs/` that metrics analysis reads.
- Each test file's docstring says what it locks; `tests/conftest.py` holds the shared fixtures (`local_seed`, `real_video_engine`, `pg_test_db`).

---

## 8. Security

- DB password lives in `/etc/xstream.env` (chmod 600, outside repo) — **never commit it or copy it into the repo**. Never commit database files or `config.json`.
- Cover images may contain private content; do not leak them in shared contexts.
- `/cache` is intentionally **not** mounted as static files (prevents direct video download).
- CORS origins from `CORS_ORIGINS` (default `localhost:3000`); `*` with credentials unsupported.
- Login password rotates daily: `rn{YYMMDD}{day % 2}` (UTC). Cookie `xstream_auth=ok`; `SECURE_COOKIES=1` in production.

---

## 9. Documentation Index

Full index with summaries: `docs/README.md`. Most-used:

| Topic | Path |
|---|---|
| Architecture decisions (rationale for §2) | `docs/design/architecture-decisions.md` |
| System architecture / playback flow | `docs/design/architecture.md` |
| Database schema & access rules | `docs/design/database.md` |
| Diff-Sync incremental sync | `docs/design/diff-sync-design.md` |
| Magnet liveness check | `docs/design/magnet-check.md` |
| X inject (star X accounts, no API) | `docs/design/x-inject.md` |
| Search page + follow-a-star (cover proxy, URL parsing) | `docs/design/search-and-follow.md` |
| SSE push architecture | `docs/design/sse-push-architecture.md` |
| ostore + play-direct (arbitrary magnet, /files drive) | `docs/design/ostore-integration.md` |
| Incremental Rust migration (BeautifulRust skills & lints) | `docs/design/rust-migration.md` |
| UI design spec (apple-design) | `docs/design/ui-design.md` |
| Ops runbook (Caddy, ports, logs, commands) | `docs/ops/runbook.md` |
| Process lifecycle (systemd) | `docs/ops/process-lifecycle.md` |
| HTTPS setup | `docs/ops/https-setup.md` |
| Post-mortems & RCAs | `docs/analysis/` |

Archive convention: new decisions → `docs/design/`, RCAs → `docs/analysis/`,
ops changes → `docs/ops/`, lessons → `docs/skill/`.

---

## 10. Memory & Handoff (nmem)

**nmem (Nowledge Mem MCP) is the sole memory system** — project knowledge lives there across sessions.

- **Before starting work**: query nmem first — `read_working_memory` for the daily briefing, `memory_search` for prior decisions and lessons.
- **After producing durable knowledge** (root causes, design decisions, verified procedures): `memory_add` with the proper `unit_type`, and keep AGENTS.md + `docs/` in sync in the same change.
- **nmem is a knowledge base, not a running log.** Each memory is a structured markdown document: `# title`, `> TL;DR` one-line conclusion, then context, rules/procedure, and file pointers. Draw flows, pipelines, state machines and layouts as ASCII graphs, not prose — plain printable ASCII only (`+ - | > < v ^`), no box-drawing characters, no Unicode arrows/bullets, no tab characters.
- **Memories are immutable.** Never `memory_update` or rewrite an existing memory. Related, corrected or reformatted knowledge → `memory_add` a new memory linked with `evolves_from_id` + `evolves_relation` (`replaces` / `enriches` / `confirms`); `memory_search` first to find the chain head.
- **Cloud Agent / CLI sessions:** `~/.cursor/mcp.json` may register `nowledge-mem` while the agent harness only exposes built-in tools (no `GetDynamicTools` namespace). Do not treat that as “nmem down”. Use **`mcporter call 'nowledge-mem.<tool>(...)'`** (reads the same MCP config; `mcporter list nowledge-mem --schema` for args). The **`nmem` CLI** defaults to `http://127.0.0.1:14242`; on hosts without a local Mem daemon, set `apiUrl` + `apiKey` in `~/.nowledge-mem/config.json` or prefer mcporter.

---

## 11. Red Lines

- Never leak private data (covers, database content, user memories)
- Never run destructive commands; `trash` > `rm`
- Process hygiene: kill by PID file only (never `pkill -f` — it matches your own shell); run builds/servers/long probes as `systemd-run` transient units (`setsid` does not survive an interrupt); keep tool calls short and poll; wrap waits in `timeout`. See `docs/skill/agent-process-hygiene.md`
- When uncertain, ask the user first
