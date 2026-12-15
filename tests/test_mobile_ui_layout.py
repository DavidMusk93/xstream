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

        # Scroll Replay list down and click a card already in view (nth(2)) so scrollTop stays exact
        list_scroller = page.locator("[data-replay-list-scroll]")
        list_scroller.evaluate("el => { el.scrollTop = 420; el.dispatchEvent(new Event('scroll')); }")
        page.wait_for_timeout(150)
        scrolled_top = list_scroller.evaluate("el => Math.round(el.scrollTop)")
        assert scrolled_top >= 300, f"Replay list did not scroll: scrollTop={scrolled_top}"

        # Tap visible card -> enters inherited StarCard Hero + Thumb Rail works view
        page.locator("[data-replay-star-card] [role='button']").nth(2).click()
        back_btn = page.locator("[data-replay-back]")
        back_btn.wait_for(state="visible", timeout=5000)

        # Wait for hero stage & test swipe left/right inside Replay works view
        replay_stage = page.locator("[data-replay-hero-stage]")
        replay_stage.wait_for(state="visible", timeout=10000)
        r_fbox = replay_stage.bounding_box()
        assert r_fbox is not None
        if page.locator("[data-replay-thumb-rail] > div").count() > 1:
            rcy = r_fbox["y"] + r_fbox["height"] * 0.5
            page.mouse.move(r_fbox["x"] + r_fbox["width"] * 0.75, rcy)
            page.mouse.down()
            page.mouse.move(r_fbox["x"] + r_fbox["width"] * 0.2, rcy, steps=8)
            page.mouse.up()
            page.wait_for_timeout(350)
            assert page.locator("[data-replay-thumb-rail]").get_attribute("data-active-index") == "1"

        # Tap '← List' -> returns to list with exact scroll position preserved!
        back_btn.click()
        page.wait_for_timeout(200)
        restored_top = list_scroller.evaluate("el => Math.round(el.scrollTop)")
        assert abs(restored_top - scrolled_top) <= 4, (
            f"Replay list forgot scrollTop on return: before={scrolled_top}, after={restored_top}"
        )

        # Close and reopen -> scroll memory still preserved
        page.get_by_role("button", name="Close").first.click()
        replay.wait_for(state="hidden", timeout=3000)

        # Verify scroll lock released and background scroll position preserved
        assert page.evaluate("getComputedStyle(document.body).position") != "fixed"
        scroll_after = page.evaluate("Math.round(window.scrollY)")
        assert abs(scroll_after - scroll_before) <= 2, (
            f"Background scroll drifted while sheet was open: before={scroll_before}, after={scroll_after}"
        )

        page.get_by_role("button", name="Delete replay").click()
        replay.wait_for(state="visible", timeout=5000)
        page.wait_for_timeout(200)
        reopened_top = list_scroller.evaluate("el => Math.round(el.scrollTop)")
        assert abs(reopened_top - scrolled_top) <= 4, (
            f"Replay list forgot scrollTop on reopen: before={scrolled_top}, reopened={reopened_top}"
        )
        page.get_by_role("button", name="Close").first.click()
        replay.wait_for(state="hidden", timeout=3000)

        # 6. Zero uncaught JS runtime errors across all mobile interactions
        assert not page_errors, f"Uncaught mobile page errors: {page_errors}"

        browser.close()
