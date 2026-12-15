"""Real mobile viewport (390x844) Playwright regression tests.

Verifies across the mobile UI:
1. Zero uncaught page errors (e.g. useDismiss crashes) & zero horizontal overflow.
2. Aura / Palette bottom sheet opens strictly inside 390x844.
3. Hero cover swipe advances & returns cleanly without freezing.
4. Comment / Danmaku bottom sheet opens strictly inside 390x844.
5. Delete Replay drawer renders large cover cards (not tiny thumbnails) and
   tapping a card enters the star's personal works preview view.

Auto-skips if local frontend (:3000) or Playwright browser is unavailable.
"""

from __future__ import annotations

import glob
import os
import urllib.request

import pytest


def _frontend_alive() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:3000/login", timeout=2) as r:
            return r.status < 500
    except Exception:
        return False


def _find_chromium_executable() -> str | None:
    for pattern in (
        "/root/.cache/ms-playwright/chromium-*/chrome-linux64/chrome",
        "/root/.cache/ms-playwright/chromium-*/chrome-linux/chrome",
    ):
        matches = sorted(glob.glob(pattern), reverse=True)
        for m in matches:
            if os.access(m, os.X_OK):
                return m
    return None


def _assert_inside_viewport(box: dict | None, label: str, vw: int = 390, vh: int = 844) -> None:
    assert box is not None, f"{label}: missing bounding box"
    assert box["x"] >= -0.5, f"{label}: overflowed left (x={box['x']})"
    assert box["x"] + box["width"] <= vw + 0.5, f"{label}: overflowed right ({box})"
    assert box["y"] >= -0.5, f"{label}: overflowed top (y={box['y']})"
    assert box["y"] + box["height"] <= vh + 0.5, f"{label}: overflowed bottom ({box})"


@pytest.mark.skipif(not _frontend_alive(), reason="local frontend :3000 not running")
def test_mobile_comment_sheet_and_delete_replay_layout():
    playwright_sync = pytest.importorskip("playwright.sync_api")

    page_errors: list[str] = []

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
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.goto("http://127.0.0.1:3000/", wait_until="domcontentloaded", timeout=15000)
        page.wait_for_selector("[data-comment-trigger]", timeout=15000)

        # 1. No horizontal overflow on mobile
        scroll_w = page.evaluate("document.documentElement.scrollWidth")
        assert scroll_w <= 390, f"Horizontal overflow detected: scrollWidth={scroll_w} > 390"

        # 2. Aura / Palette sheet opens strictly inside 390x844
        page.locator("[data-aura-trigger]").first.click()
        aura_sheet = page.locator("[data-aura-sheet]")
        aura_sheet.wait_for(state="visible", timeout=5000)
        _assert_inside_viewport(aura_sheet.bounding_box(), "Aura sheet")
        page.get_by_role("button", name="Close palette").click()
        aura_sheet.wait_for(state="hidden", timeout=3000)

        # 3. Hero swipe left and back right works cleanly
        frame = page.locator(".hero-frame").first
        fbox = frame.bounding_box()
        assert fbox is not None
        cy = fbox["y"] + fbox["height"] * 0.5
        page.mouse.move(fbox["x"] + fbox["width"] * 0.75, cy)
        page.mouse.down()
        page.mouse.move(fbox["x"] + fbox["width"] * 0.2, cy, steps=8)
        page.mouse.up()
        page.wait_for_timeout(400)
        assert page.locator(".thumb-rail").first.get_attribute("data-active-index") == "1"

        page.mouse.move(fbox["x"] + fbox["width"] * 0.2, cy)
        page.mouse.down()
        page.mouse.move(fbox["x"] + fbox["width"] * 0.75, cy, steps=8)
        page.mouse.up()
        page.wait_for_timeout(400)
        assert page.locator(".thumb-rail").first.get_attribute("data-active-index") == "0"

        # 4. Comment sheet opens strictly inside 390x844 viewport
        page.locator("[data-comment-trigger]").first.click()
        sheet = page.locator("[data-comment-sheet]")
        sheet.wait_for(state="visible", timeout=5000)
        box = sheet.bounding_box()
        _assert_inside_viewport(box, "Comment sheet")
        assert box is not None and box["width"] >= 350
        page.get_by_role("button", name="Close comments").click()
        sheet.wait_for(state="hidden", timeout=3000)

        # 5. Delete Replay drawer opens with scroll lock, large cover cards & enters star works view
        page.evaluate("window.scrollTo({ top: 320, behavior: 'instant' })")
        page.wait_for_timeout(100)
        scroll_before = page.evaluate("Math.round(window.scrollY)")

        page.get_by_role("button", name="Delete replay").click()
        replay = page.locator("[data-deleted-replay-sheet]")
        replay.wait_for(state="visible", timeout=5000)
        _assert_inside_viewport(replay.bounding_box(), "Delete Replay sheet")

        # Verify body is scroll-locked (touch/scroll isolated from background page)
        body_pos = page.evaluate("getComputedStyle(document.body).position")
        assert body_pos == "fixed", f"Expected body scroll lock (position: fixed), got {body_pos}"

        first_card = page.locator("[data-replay-star-card]").first
        first_card.wait_for(state="visible", timeout=10000)
        cbox = first_card.bounding_box()
        assert cbox is not None
        assert cbox["width"] >= 300, f"Replay card should be full-width on mobile, got {cbox['width']}"
        assert cbox["height"] >= 200, f"Replay card cover too small, got height={cbox['height']}"

        first_card.locator("button").first.click()
        page.get_by_role("button", name="Back to replay list").wait_for(state="visible", timeout=5000)
        page.get_by_role("button", name="Close").first.click()
        replay.wait_for(state="hidden", timeout=3000)

        # Verify scroll lock released and scroll position preserved
        assert page.evaluate("getComputedStyle(document.body).position") != "fixed"
        scroll_after = page.evaluate("Math.round(window.scrollY)")
        assert abs(scroll_after - scroll_before) <= 2, (
            f"Background scroll drifted while sheet was open: before={scroll_before}, after={scroll_after}"
        )

        # 6. Zero uncaught JS runtime errors across all mobile interactions
        assert not page_errors, f"Uncaught mobile page errors: {page_errors}"

        browser.close()
