# Operations Runbook

Production operations: Caddy, ports, logging, data refresh, common commands.
For systemd service config see `docs/ops/process-lifecycle.md`; for HTTPS/TLS
architecture see `docs/ops/https-setup.md`.

## Caddy Reverse Proxy

Caddy serves the production domain on 443 with auto-provisioned Let's Encrypt
certificates. The domain is operational config — it lives only in the
`XSTREAM_DOMAIN` environment variable (drop-in in
`/etc/systemd/system/caddy.service.d/`), injected into the repo Caddyfile's
`{$XSTREAM_DOMAIN}` placeholder at load time:

- `/images/*` → served directly from disk bind mount `/var/lib/caddy/xstream-images`
  (requires `mount --bind /root/xstream/images /var/lib/caddy/xstream-images`),
  with `Cache-Control: public, max-age=604800, immutable`
- `/api/*`, `/stream/*`, `/torrent/*`, `/cache/*` → `localhost:8765`
- Everything else → `localhost:3000` (Nuxt SSR, 10s dial / 30s response timeout)
- **HTTP/3 (QUIC) is disabled** — mobile networks throttle/drop UDP, causing 50–80s cover loads

The live config is `/etc/caddy/Caddyfile` (unit `caddy.service`); the repo
`Caddyfile` is the source of truth — copy it over, then reload:

```bash
cp /root/xstream/Caddyfile /etc/caddy/Caddyfile
systemctl reload caddy
```

## Port Allocation

| Port | Service | Notes |
|------|---------|-------|
| 80 | Caddy | HTTP-01 challenge, `/health` |
| 443 | Caddy | HTTPS reverse proxy |
| 3000 | Nuxt frontend | SSR rendering |
| 8765 | FastAPI backend | BitTorrent + HTTP API |
| 6080 | noVNC / websockify | Browser fallback for the test display |
| 21118 | RustDesk direct IP | Preferred native remote desktop over Tailscale |

## RustDesk Remote Desktop

RustDesk 1.5.3 is the preferred remote desktop for the shared `DISPLAY=:99`
session. It uses native video codecs and clipboard synchronization; noVNC is
only a browser fallback. Connect a native RustDesk client to Tailscale address
`100.90.17.5` (direct IP access, port 21118) and use the permanent password set
with `rustdesk --password`.

The server options live in `/root/.config/rustdesk/RustDesk2.toml`:

```toml
[options]
direct-server = 'Y'
direct-access-port = '21118'
approve-mode = 'password'
verification-method = 'use-permanent-password'
image-quality = 'custom'
custom-image-quality = '80.0'
custom-fps = '60'
codec-preference = 'auto'
```

Install the systemd drop-in, which orders RustDesk after the display and
replaces the package's broad `pkill -f` stop command with cgroup cleanup:

```bash
install -d -m 755 /etc/systemd/system/rustdesk.service.d
install -m 644 deploy/rustdesk-override.conf /etc/systemd/system/rustdesk.service.d/override.conf
systemctl daemon-reload
systemctl restart rustdesk
```

## VNC Test Browser

`vnc-testing.service` runs a shared `DISPLAY=:99` test browser session at
1600×900 and starts Chromium with a persistent profile in
`/root/.vnc/chrome-profile`. The source files are `scripts/run-vnc-session.sh` and
`deploy/vnc-testing.service`; install and restart them with:

```bash
install -m 755 scripts/run-vnc-session.sh /root/run-vnc-session.sh
install -m 644 deploy/vnc-testing.service /etc/systemd/system/vnc-testing.service
systemctl daemon-reload
systemctl restart vnc-testing.service
```

For remote browser access, use quality 4 instead of the noVNC default 6:

```text
http://<host>:6080/vnc.html?autoconnect=1&resize=scale&quality=4&compression=2
```

Port 6080 has no TLS; use Tailscale or SSH forwarding on untrusted networks.
Native RFB port 5900 is loopback-only. For a native VNC client, create an SSH
tunnel first, then connect to the forwarded local port:

```bash
ssh -N -L 5900:127.0.0.1:5900 root@<host>
```

## Logging

- Backend log directory: `/root/xstream/logs/` (override with `LOG_DIR` env var)
- Per-module files named after the logger: `backend.log`, `backend-access.log`, `torrent-engine.log`, `video-stream.log`, `stream-router.log`, `piece-tracker.log`, `db-ops.log`, `db-write-queue.log`, `sync.log`, `events.log`, `events-router.log`…
- 10MB rollover per file, keep 5 backups
- trace_id chain tracking (HTTP header `x-trace-id`; middleware generates one if absent)
- Environment variable `LOG_JSON=1` switches to JSON output
- CLI log query tool: `python3 core/log_viewer.py tail -n 50`

## Data Refresh & Covers

```bash
# Refresh title data (scrapers v2 pipeline → PostgreSQL, then prints stats)
./refresh.sh [config.json]

# Export covers from title_covers blobs to images/titles/{code}/{code}.jpg
# (also generates {code}_thumb.jpg, 400px wide, for list/grid views, plus
# {code}_thumb.webp / {code}_mid.webp — the format /api/stars prefers)
.venv/bin/python scripts/export_covers.py

# Backfill only the WebP mirrors for covers already on disk (idempotent)
.venv/bin/python scripts/export_covers.py --webp-only

# Walk the deep ijavtorrent actress backlog that the 3-page sync walk
# intentionally skips (paginated listings). --dry-run first; it is resumable,
# respects the >=1080p/cover/attribution rules and writes through the sink.
.venv/bin/python scripts/backfill_ijav_catalog.py --dry-run
.venv/bin/python scripts/backfill_ijav_catalog.py --stars MIKR-138 --max-pages 40

# Repair titles with no cover blob and no exported JPEG (they 404 through
# /api/cover and show as broken images). Restart the backend afterwards.
.venv/bin/python scripts/repair_missing_covers.py --dry-run
.venv/bin/python scripts/repair_missing_covers.py

# Fetch actor covers from DMM/FANZA CDN and base64-encode them
./fetch-covers.sh [config.json]
./b64-encode.sh [image-dir]
```

`/api/stars` returns ready-to-use cover URLs: static
`/images/titles/{code}/{code}.jpg` (plus `cover_thumb_url` for the 400px
variant and `cover_mid_url` for the 800px hero variant) when the files exist
on disk (`.webp` when the mirror exists, `.jpg` otherwise), otherwise
`/api/cover/{code}`. The payload only carries fields the
frontend renders (no views/likes/charming_intro/download_url). Titles carry
the BitTorrent info-hash (`btih`), not the full magnet URI; the copy-magnet
button resolves the full URI via `GET /api/stars/titles/{code}/magnet`.
`/api/cover/{code}` itself resolves disk static file (307 redirect) →
in-memory LRU → `title_covers` blob (+ disk backfill), so new titles never
404 even if the disk export lagged. `?thumb=1` redirects to the small
`{code}_thumb.webp` (or `.jpg`) variant when it exists.

## Common Commands

```bash
# View backend logs
journalctl -u xstream-backend -f

# Check torrent status
curl -s http://localhost:8765/torrent/status/<hash> | python3 -m json.tool

# Check sparse file real size
stat --format="logical=%s actual=%b*%B=%B" /root/xstream/cache/torrent/<hash>/.../*.mp4

# View cache metrics
curl -s http://localhost:8765/api/cache/metrics | python3 -m json.tool

# Trigger / inspect magnet liveness check (historical sweep)
.venv/bin/python scripts/check_magnets.py --scope all

# Health check
curl -s http://localhost:8765/api/health

# DB stats
python3 -m core.db stats

# Ad-hoc SQL against the live database
set -a; . /etc/xstream.env; set +a
psql "$XSTREAM_PG_DSN"

# Table bloat: PostgreSQL autovacuum reclaims dead tuples continuously —
# the DuckDB rewrite-on-UPDATE bloat problem is gone. If a table ever does
# bloat (check pg_stat_user_tables n_dead_tup), use:
#   VACUUM (ANALYZE) titles;
# or pg_repack for lock-free shrinkage.
```
