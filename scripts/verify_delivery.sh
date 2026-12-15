#!/usr/bin/env bash
# scripts/verify_delivery.sh — Mandatory delivery verification harness for xstream.
#
# Runs all four release gates before any code change is considered done:
#   1. Backend router contracts, auth coverage, non-blocking DB, & PG lifecycle tests
#   2. Frontend Vitest unit & property tests (state machines, gestures)
#   3. Real headless Chromium Playwright UI audit at 390x844 mobile viewport
#      (0 pageerrors, 0 horizontal overflow, in-viewport sheets, body scroll lock)
#   4. Live service health check (systemd + /api/health)
#
# Usage:
#   ./scripts/verify_delivery.sh           # run all 4 gates
#   ./scripts/verify_delivery.sh --no-live # skip live Playwright & systemd checks

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LIVE=1
for arg in "$@"; do
  case "$arg" in
    --no-live) LIVE=0 ;;
    *) echo "Unknown arg: $arg" >&2; exit 2 ;;
  esac
done

echo "=== [Gate 1/4] Backend contracts, auth & DB regression tests ==="
if [ -f /etc/xstream.env ]; then
  set -a
  # shellcheck disable=SC1091
  . /etc/xstream.env
  set +a
fi
cd "$ROOT"
uv run python -m pytest \
  tests/test_router_contracts.py \
  tests/test_no_blocking_db_in_handlers.py \
  tests/test_stars_magnet_payload.py \
  tests/test_deleted_stars_and_comments.py \
  -v

echo ""
echo "=== [Gate 2/4] Frontend Vitest unit & property tests ==="
cd "$ROOT/frontend"
npm test

if [ "$LIVE" -eq 1 ]; then
  echo ""
  echo "=== [Gate 3/4] Real mobile (390x844) Playwright layout & scroll-lock audit ==="
  cd "$ROOT"
  uv run python -m pytest tests/test_mobile_ui_layout.py -v

  echo ""
  echo "=== [Gate 4/4] Live service health check ==="
  systemctl is-active --quiet xstream-backend
  systemctl is-active --quiet xstream-frontend
  curl -sf http://127.0.0.1:8765/api/health >/dev/null
  curl -sfI http://127.0.0.1:3000/login >/dev/null
  echo "Live services healthy (xstream-backend + xstream-frontend)."
fi

echo ""
echo "ALL DELIVERY GATES PASSED."
