"""scripts/xstream_watchdog.py — Lightweight health watchdog for xstream services.

Probes local health endpoints for xstream-backend, xstream-frontend, and
xstream-bt. If a unit fails MAX_FAILURES consecutive checks (default 2, i.e.
2 minutes on a 60s timer), restarts that unit via systemctl so silent event-loop
hangs or deadlocks self-heal automatically.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

STATE_PATH = "/run/xstream-watchdog.json"
TIMEOUT_SECS = 5
MAX_FAILURES = 2

TARGETS: list[tuple[str, str]] = [
    ("xstream-backend.service", "http://127.0.0.1:8765/api/health"),
    ("xstream-frontend.service", "http://127.0.0.1:3000/login"),
    ("xstream-bt.service", "http://127.0.0.1:8766/health"),
    ("caddy.service", "http://127.0.0.1:80/health"),
]


def _load_state() -> dict[str, int]:
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return {str(k): int(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def _save_state(state: dict[str, int]) -> None:
    tmp = f"{STATE_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_PATH)


def _probe(url: str) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "xstream-watchdog/1.0"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECS) as resp:
            if 200 <= resp.status < 400:
                return True, f"HTTP {resp.status}"
            return False, f"HTTP {resp.status}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def main() -> int:
    state = _load_state()
    restarted = 0
    for unit, url in TARGETS:
        ok, detail = _probe(url)
        if ok:
            if state.get(unit, 0) > 0:
                print(f"[watchdog] {unit} recovered ({detail})", flush=True)
            state[unit] = 0
            continue

        fails = state.get(unit, 0) + 1
        state[unit] = fails
        print(
            f"[watchdog] {unit} probe failed ({fails}/{MAX_FAILURES}): {detail}",
            file=sys.stderr,
            flush=True,
        )
        if fails >= MAX_FAILURES:
            print(f"[watchdog] restarting wedged unit {unit}", file=sys.stderr, flush=True)
            subprocess.run(["systemctl", "restart", unit], check=False)
            state[unit] = 0
            restarted += 1

    _save_state(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
