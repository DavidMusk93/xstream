"""Real mobile viewport (390x844) Playwright regression tests.

Verifies:
1. No horizontal page overflow on mobile.
2. Comment / Danmaku sheet stays strictly inside the 390x844 viewport.
3. Delete Replay drawer renders large cover cards (not tiny thumbnails) and
   tapping a card enters the star's personal works preview view.

Auto-skips if local frontend (:3000) or Playwright browser is unavailable.
"""

from __future__ import annotations

import urllib.request

import pytest


def _frontend_alive() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:3000/login", timeout=2) as r:
            return r.status < 500
    except Exception:
        return False


def _find_chromium_executable() -> str | None:
    import glob
    import os

    for pattern in (
        "/root/.cache/ms-playwright/chromium-*/chrome-linux64/chrome",
        "/root/.cache/ms-playwright/chromium-*/chrome-linux/chrome",
    ):
        matches = sorted(glob.glob(pattern), reverse=True)
        for m in matches:
            if os.access(m, os.X_OK):
                return m
    return None


@pytest.mark.skipif(not _frontend_alive(), reason="local frontend :3000 not running")
def test_mobile_comment_sheet_and_delete_replay_layout():
    playwright_sync = pytest.importorskip("playwright.sync_api")

    with playwright_sync.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:
            exe = _find_chromium_executable()
            if not exe:
                pytest.skip(f"Playwright chromium unavailable: {exc}")
            browser = p.chromium.launch(headless=True, executable_path=exe)

        ctx = browser.new_context(
            viewport={"width": 390, "height": 844},
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
        )
        ctx.add_cookies([
            {"name": "xstream_auth", "value": "ok", "url": "http://127.0.0.1:3000"},
        ])
        page = ctx.new_page()
        page.goto("http://127.0.0.1:3000/", wait_until="domcontentloaded", timeout=15000)
        page.wait_for_selector("[data-comment-trigger]", timeout=15000)

        # 1. No horizontal overflow on mobile
        scroll_w = page.evaluate("document.documentElement.scrollWidth")
        assert scroll_w <= 390, f"Horizontal overflow detected: scrollWidth={scroll_w} > 390"

        # 2. Comment sheet opens strictly inside 390x844 viewport
        page.locator("[data-comment-trigger]").first.click()
        sheet = page.locator("[data-comment-sheet]")
        sheet.wait_for(state="visible", timeout=5000)
        box = sheet.bounding_box()
        assert box is not None
        assert box["x"] >= -0.5, f"Comment sheet overflowed left: x={box['x']}"
        assert box["x"] + box["width"] <= 390.5, f"Comment sheet overflowed right: {box}"
        assert box["y"] >= 0, f"Comment sheet overflowed top: y={box['y']}"
        assert box["y"] + box["height"] <= 844.5, f"Comment sheet overflowed bottom: {box}"
        assert box["width"] >= 350, f"Comment sheet too narrow on mobile: {box['width']}"

        # Close comment sheet
        page.get_by_role("button", name="Close comments").click()
        sheet.wait_for(state="hidden", timeout=3000)

        # 3. Delete Replay drawer opens with large cover cards & enters star works view
        page.get_by_role("button", name="Delete replay").click()
        replay = page.locator("[data-deleted-replay-sheet]")
        replay.wait_for(state="visible", timeout=5000)
        rbox = replay.bounding_box()
        assert rbox is not None
        assert rbox["x"] >= -0.5 and rbox["x"] + rbox["width"] <= 390.5

        first_card = page.locator("[data-replay-star-card]").first
        first_card.wait_for(state="visible", timeout=10000)
        cbox = first_card.bounding_box()
        assert cbox is not None
        assert cbox["width"] >= 300, f"Replay card should be full-width on mobile, got {cbox['width']}"
        assert cbox["height"] >= 200, f"Replay card cover too small, got height={cbox['height']}"

        # Tap the card -> enters personal works view with Back button
        first_card.locator("button").first.click()
        page.get_by_role("button", name="Back to replay list").wait_for(state="visible", timeout=5000)

        browser.close()
