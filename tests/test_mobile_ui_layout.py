"""Real mobile viewport (390x844) Playwright regression tests.

Verifies across the mobile UI:
1. Zero uncaught page errors (e.g. useDismiss crashes) & zero horizontal overflow.
2. Aura / Palette bottom sheet opens strictly inside 390x844.
3. Hero cover swipe advances & returns cleanly without freezing.
4. Comment / Danmaku bottom sheet opens strictly inside 390x844.
5. Replay is the fourth homepage view mode (Latest/Added/Liked/Replay
   pills) reusing StarCard shelves: works sync lazily per visible card,
   swipe/sync/restore affordances match the library shelves.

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
        deleted_requests: list[str] = []
        page.on("request", lambda r: deleted_requests.append(r.url) if "/api/stars/deleted" in r.url else None)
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

        # 5. Replay is the fourth homepage view mode (Latest/Added/Liked/Replay pills):
        #    same StarCard shelves, works sync lazily per visible card.
        replay_pill = page.get_by_role("radio", name="Replay")
        replay_pill.evaluate("el => el.scrollIntoView({ block: 'center', behavior: 'instant' })")
        page.wait_for_timeout(200)
        list_fetches_before = sum(1 for u in deleted_requests if "/api/stars/deleted?" in u or u.endswith("/api/stars/deleted"))
        replay_pill.click()
        panel = page.locator("[data-replay-panel]")
        panel.wait_for(state="visible", timeout=10000)
        pbox = panel.bounding_box()
        assert pbox is not None and pbox["x"] >= -0.5 and pbox["x"] + pbox["width"] <= 390.5, f"Replay panel overflowed viewport width: {pbox}"
        # Replay is normal page flow — no body scroll lock (that was the sheet design)
        assert page.evaluate("getComputedStyle(document.body).position") != "fixed"

        first_card = page.locator("[data-replay-panel-card]").first
        first_card.wait_for(state="visible", timeout=10000)
        first_card.evaluate("el => el.scrollIntoView({ block: 'start' })")
        page.wait_for_timeout(300)

        # StarCard hero shelf (same expression as library) after lazy sync-pull
        hero = page.locator("[data-replay-panel-card]").first.locator(".hero-frame")
        hero.wait_for(state="visible", timeout=30000)
        hbox = hero.bounding_box()
        assert hbox is not None and hbox["width"] >= 300 and hbox["height"] >= 200, f"Replay hero too small: {hbox}"

        # Lazy + efficient guard: entering Replay reuses the shared deleted list
        # (no extra list GET) and virtualizes the 200+ star rows — only a small
        # handful may have DOM mounted, never all 219 heavy shelves at once.
        list_fetches_after = sum(1 for u in deleted_requests if "/api/stars/deleted?" in u or u.endswith("/api/stars/deleted"))
        assert list_fetches_after == list_fetches_before, (
            f"Entering Replay should not refetch the deleted list: before={list_fetches_before}, after={list_fetches_after}"
        )
        replay_perf = page.evaluate("""() => {
          const panel = document.querySelector('[data-replay-panel]')
          const rows = [...document.querySelectorAll('[data-replay-panel-card]')]
          return {
            panelNodes: panel ? panel.querySelectorAll('*').length : 0,
            mounted: rows.filter(r => r.children.length > 0).length,
            rows: rows.length,
          }
        }""")
        assert replay_perf["rows"] > 20, f"expected the replay list to render: {replay_perf}"
        assert replay_perf["mounted"] <= 12, f"Replay mounted too many cards at once: {replay_perf}"
        assert replay_perf["panelNodes"] < 2500, f"Replay DOM should stay small (lazy mount): {replay_perf}"
        works_reqs = [u for u in deleted_requests if "/works" in u]
        assert len(works_reqs) <= 8, f"Replay prefetched too many works: {len(works_reqs)}"

        # Swipe advances the replay shelf like a library shelf
        rail = page.locator("[data-replay-panel-card]").first.locator(".thumb-rail")
        if rail.locator("> div").count() > 1:
            cy = hbox["y"] + hbox["height"] * 0.5
            page.mouse.move(hbox["x"] + hbox["width"] * 0.75, cy)
            page.mouse.down()
            page.mouse.move(hbox["x"] + hbox["width"] * 0.2, cy, steps=8)
            page.mouse.up()
            page.wait_for_timeout(400)
            assert rail.get_attribute("data-active-index") == "1"

        # Restore lives on the StarCard header in replay mode (presence only — never click: it mutates the live library)
        page.locator("[data-replay-panel-card]").first.locator("[data-replay-restore]").wait_for(state="visible", timeout=5000)

        # Per-star sync button pulls latest works and settles back to enabled
        sync_btn = page.locator("[data-replay-sync]").first
        sync_btn.wait_for(state="visible", timeout=5000)
        sync_btn.evaluate("el => el.scrollIntoView({ block: 'center', behavior: 'instant' })")
        page.wait_for_timeout(300)
        sync_btn.click()
        page.wait_for_timeout(300)
        page.wait_for_function(
            "() => { const b = document.querySelector('[data-replay-sync]'); return b && !b.disabled; }",
            timeout=30000,
        )

        # Destructive remove is low-priority and must ask for confirmation:
        # opening the confirm sheet must not remove anything until confirmed.
        dismiss_btn = page.locator("[data-replay-panel-card]").first.locator("[data-replay-dismiss]")
        dismiss_btn.evaluate("el => el.scrollIntoView({ block: 'center', behavior: 'instant' })")
        page.wait_for_timeout(200)
        dismiss_btn.click()
        confirm_dialog = page.get_by_role("dialog", name="Remove from Replay permanently?")
        confirm_dialog.wait_for(state="visible", timeout=5000)
        confirm_dialog.get_by_role("button", name="Cancel").click()
        confirm_dialog.wait_for(state="hidden", timeout=3000)
        assert page.locator("[data-replay-panel-card]").first.is_visible()

        # Replay persists its list + works previews locally so a revisit can
        # paint real cards before the network answers.
        page.wait_for_function(
            "() => { const raw = localStorage.getItem('xstream.replay.works.v1'); return !!localStorage.getItem('xstream.replay.list.v1') && !!raw && raw.length > 2; }",
            timeout=10000,
        )

        # Switch back to Latest (library shelves return), then Replay again (mode round-trip)
        latest_pill = page.get_by_role("radio", name="Latest")
        latest_pill.evaluate("el => el.scrollIntoView({ block: 'center', behavior: 'instant' })")
        page.wait_for_timeout(200)
        latest_pill.click()
        page.wait_for_timeout(500)
        assert page.locator("[data-replay-panel-card]").first.is_hidden()
        replay_pill.evaluate("el => el.scrollIntoView({ block: 'center', behavior: 'instant' })")
        page.wait_for_timeout(200)
        replay_pill.click()
        page.locator("[data-replay-panel-card]").first.wait_for(state="visible", timeout=10000)
        page.locator("[data-replay-panel-card]").first.locator(".hero-frame").wait_for(state="visible", timeout=30000)

        # 6. Zero uncaught JS runtime errors across all mobile interactions
        assert not page_errors, f"Uncaught mobile page errors: {page_errors}"

        browser.close()
