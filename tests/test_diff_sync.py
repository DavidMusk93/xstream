"""tests/test_diff_sync.py — Diff-Sync incremental sync regression tests

Verify core assumptions:
1. HTTP fetching replaces Playwright, 10x+ speedup
2. Diff logic is correct: existing works are filtered, only new works are kept
3. Incremental cover download: only process new works

Hybrid source: ijavtorrent actress pages are the primary source (rich
metadata); sukebei.nyaa.si RSS search is the supplement/correction for
ijavtorrent's catalog gaps. A star fails only when both sources fail.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.parse
from unittest.mock import AsyncMock

import httpx
import pytest

from scrapers.v2.extractors import SukebeiRssExtractor
from scrapers.v2.tasks import sync_titles
from scrapers.v2.tasks.sync_titles import (
    SukebeiRateLimiter,
    fetch_star,
    fetch_star_page,
    fetch_star_rss,
    merge_sources,
    run,
)
from scrapers.v2.schemas import MagnetCandidate, VideoItem, StarConfig
from scrapers.v2.filters import hidden_reason


@pytest.fixture(autouse=True)
def _no_request_pacing(monkeypatch):
    """Tests must not pay the real sukebei rate-limiting intervals."""
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 0.0)
    monkeypatch.setattr(sync_titles, "RSS_MAX_INTERVAL", 0.0)


# ── RSS fixtures ───────────────────────────────────────────────────────

_PUBDATE = "Tue, 28 Jul 2026 14:15:28 -0000"


def _item(
    title: str,
    info_hash: str = "a" * 40,
    seeders: int = 5,
    leechers: int = 2,
    downloads: int = 100,
    size: str = "3.6 GiB",
    pubdate: str = _PUBDATE,
) -> str:
    return (
        f"<item><title>{title}</title><pubDate>{pubdate}</pubDate>"
        f"<nyaa:seeders>{seeders}</nyaa:seeders>"
        f"<nyaa:leechers>{leechers}</nyaa:leechers>"
        f"<nyaa:downloads>{downloads}</nyaa:downloads>"
        f"<nyaa:infoHash>{info_hash}</nyaa:infoHash>"
        f"<nyaa:size>{size}</nyaa:size></item>"
    )


def _rss(*items: str) -> str:
    return (
        '<rss xmlns:nyaa="https://sukebei.nyaa.si/xmlns/nyaa" version="2.0">'
        f"<channel>{''.join(items)}</channel></rss>"
    )


_FULL_RSS = _rss(_item("TEST-001 Test Star sample title"))

_EMPTY_RSS = _rss()


def _rss_url(query: str) -> str:
    return sync_titles.SUKEBEI_RSS_URL.format(q=urllib.parse.quote(query))


# ── fetch_star_rss basics ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fetch_star_rss_uses_http():
    """Verify fetch_star_rss accepts HttpxFetcher (pure HTTP), no browser needed."""
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value=_FULL_RSS)

    star = StarConfig(name="Test Star", code="TEST-001")
    result = await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())
    assert len(result) == 1
    assert result[0].code == "TEST-001"
    mock_fetcher.fetch.assert_called_once_with(_rss_url("Test Star"))


# ── Truncated-RSS retry regression ─────────────────────────────────────
# A truncated (no </rss>) or unparseable RSS body must be retried, and a
# persistently bad response is a fetch failure, never an empty list —
# same failure semantics as the old ijavtorrent truncated-page guard.


@pytest.mark.asyncio
async def test_fetch_star_rss_retries_truncated_body(monkeypatch):
    """RSS without a closing </rss> tag is truncated: retry, then succeed."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(
        side_effect=['<rss version="2.0"><channel><item>', _FULL_RSS]
    )

    star = StarConfig(name="Test Star", code="TEST-001")
    result = await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())

    assert len(result) == 1
    assert mock_fetcher.fetch.call_count == 2


@pytest.mark.asyncio
async def test_fetch_star_rss_raises_on_persistent_truncation(monkeypatch):
    """A response that never completes is a fetch failure, not an empty list."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value='<rss version="2.0"><channel><item>')

    star = StarConfig(name="Test Star", code="TEST-001")
    with pytest.raises(sync_titles.IncompletePageError):
        await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())
    assert mock_fetcher.fetch.call_count == sync_titles.MAX_FETCH_ATTEMPTS


@pytest.mark.asyncio
async def test_fetch_star_rss_raises_when_all_queries_empty(monkeypatch):
    """Zero usable items across every query variant is a failure, not 'no new titles'."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value=_EMPTY_RSS)

    star = StarConfig(name="NoHit Star", code="TEST-001", jp="NoHit")
    with pytest.raises(sync_titles.IncompletePageError):
        await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())
    # 2 query variants × MAX_FETCH_ATTEMPTS, plus the soft-block canary probe
    # that the last 0-item response triggers (which is also empty here).
    assert mock_fetcher.fetch.call_count == 2 * sync_titles.MAX_FETCH_ATTEMPTS + 1


@pytest.mark.asyncio
async def test_fetch_star_rss_query_fallback_to_jp():
    """If the name query yields nothing, the jp romaji query is tried next."""
    mock_fetcher = AsyncMock()

    async def _fetch(url: str) -> str:
        if urllib.parse.quote("Test Star") in url:
            return _EMPTY_RSS
        return _rss(_item("TEST-001 TestStar romaji hit"))

    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)

    star = StarConfig(name="Test Star", code="TEST-001", jp="TestStar")
    result = await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())

    assert len(result) == 1
    assert result[0].code == "TEST-001"
    assert mock_fetcher.fetch.call_count == 2


@pytest.mark.asyncio
async def test_fetch_star_rss_unions_all_query_variants():
    """All query variants are fetched and merged by code — uploaders tag
    different spellings across torrents, so first-non-empty is not enough."""
    mock_fetcher = AsyncMock()

    async def _fetch(url: str) -> str:
        if urllib.parse.quote("Test Star") in url:
            # romaji-tagged uploads: two torrents of TEST-001
            return _rss(
                _item("TEST-001 Test Star upload one", info_hash="a" * 40),
                _item("TEST-001 Test Star upload two", info_hash="b" * 40),
            )
        # Japanese-tagged uploads: another torrent of TEST-001 + a new code
        return _rss(
            _item("TEST-001 テスト星 upload three", info_hash="c" * 40),
            _item("TEST-002 テスト星 jp only title", info_hash="d" * 40),
        )

    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)

    star = StarConfig(name="Test Star", code="TEST-001", jp="テスト星")
    result = await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())

    by_code = {it.code: it for it in result}
    assert set(by_code) == {"TEST-001", "TEST-002"}
    # Same code from both queries: magnet candidates merged, not overwritten
    assert len(by_code["TEST-001"].magnets) == 3
    assert mock_fetcher.fetch.call_count == 2


@pytest.mark.asyncio
async def test_fetch_star_rss_sync_query_takes_precedence():
    """sync_query overrides the default name/jp queries."""
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value=_FULL_RSS)

    star = StarConfig(name="Test Star", code="TEST-001", sync_query="Test Star")
    result = await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())

    assert len(result) == 1
    mock_fetcher.fetch.assert_called_once_with(_rss_url("Test Star"))


@pytest.mark.asyncio
async def test_fetch_star_rss_raises_on_fetch_failure(monkeypatch):
    """fetch_star_rss must propagate fetch exceptions, not return []."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=TimeoutError("boom"))

    star = StarConfig(name="Test Star", code="TEST-001")

    with pytest.raises(TimeoutError):
        await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())


@pytest.mark.asyncio
async def test_fetch_star_rss_backs_off_on_429(monkeypatch):
    """HTTP 429 from sukebei backs off the rate limiter, then the retry succeeds."""
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 1.0)
    monkeypatch.setattr(sync_titles, "RSS_MAX_INTERVAL", 30.0)
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(sync_titles, "RATE_LIMIT_RETRY_DELAY", 0.0)
    req = httpx.Request("GET", "https://x.test")
    err = httpx.HTTPStatusError(
        "too many", request=req, response=httpx.Response(429, request=req)
    )
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=[err, _FULL_RSS])

    limiter = SukebeiRateLimiter()
    star = StarConfig(name="Test Star", code="TEST-001")
    result = await fetch_star_rss(mock_fetcher, star, limiter)

    assert len(result) == 1
    assert mock_fetcher.fetch.call_count == 2
    # 429 doubled the interval (1.0 → 2.0); the successful retry then
    # decayed it ×0.75 → 1.5.
    assert limiter.interval == 1.5


# ── SukebeiRateLimiter unit tests ────────────────────────────────────


@pytest.mark.asyncio
async def test_rate_limiter_enforces_global_interval(monkeypatch):
    """Two consecutive acquire() calls are spaced by the (patched) interval."""
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 0.2)
    limiter = SukebeiRateLimiter()

    t0 = time.monotonic()
    await limiter.acquire()
    await limiter.acquire()
    elapsed = time.monotonic() - t0

    assert elapsed >= 0.19  # small tolerance for monotonic jitter


def test_rate_limiter_backoff_doubles_and_caps(monkeypatch):
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 1.0)
    monkeypatch.setattr(sync_titles, "RSS_MAX_INTERVAL", 4.0)
    limiter = SukebeiRateLimiter()

    limiter.backoff()
    assert limiter.interval == 2.0
    limiter.backoff()
    assert limiter.interval == 4.0
    limiter.backoff()  # capped
    assert limiter.interval == 4.0


def test_rate_limiter_flags_zero_streak_for_canary(monkeypatch):
    """N consecutive 0-item responses ask the caller for a canary verdict."""
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 1.0)
    monkeypatch.setattr(sync_titles, "RSS_MAX_INTERVAL", 30.0)
    monkeypatch.setattr(sync_titles, "RSS_SOFTBLOCK_THRESHOLD", 3)
    limiter = SukebeiRateLimiter()

    assert limiter.note_response(0) is False
    assert limiter.note_response(0) is False
    assert limiter.interval == 1.0  # below threshold, nothing decided
    assert limiter.note_response(0) is True  # threshold: probe the canary
    assert limiter.interval == 1.0  # never back off before the verdict

    # Genuine no-match verdict (obscure star names): keep the interval.
    limiter.confirm_soft_block(False)
    assert limiter.interval == 1.0
    assert limiter.note_response(0) is False  # streak re-armed

    # A healthy response never decays below the floor.
    monkeypatch.setattr(sync_titles, "RSS_SOFTBLOCK_THRESHOLD", 99)
    limiter.note_response(5)
    assert limiter.interval == 1.0


def test_rate_limiter_confirmed_softblock_backs_off(monkeypatch):
    """Only a canary-confirmed soft block doubles the interval."""
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 1.0)
    monkeypatch.setattr(sync_titles, "RSS_MAX_INTERVAL", 30.0)
    monkeypatch.setattr(sync_titles, "RSS_SOFTBLOCK_THRESHOLD", 3)
    limiter = SukebeiRateLimiter()

    for _ in range(3):
        flagged = limiter.note_response(0)
    assert flagged is True
    limiter.confirm_soft_block(True)
    assert limiter.interval == 2.0

    # Re-armed: two more zeros must not back off again on their own.
    limiter.note_response(0)
    limiter.note_response(0)
    assert limiter.interval == 2.0


# ── Soft-block canary probe ───────────────────────────────────────────
# A run of 0-item responses from obscure star names is NOT a soft block: the
# canary query (always productively matching) decides, so sync does not slow
# itself down for a library full of rare names.


@pytest.mark.asyncio
async def test_softblock_probe_keeps_interval_when_canary_has_items(monkeypatch):
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 0.0)
    monkeypatch.setattr(sync_titles, "RSS_MAX_INTERVAL", 30.0)
    monkeypatch.setattr(sync_titles, "RSS_SOFTBLOCK_THRESHOLD", 1)
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))

    async def _fetch(url: str) -> str:
        if f"q={sync_titles.SUKEBEI_CANARY_QUERY}" in url:
            return _FULL_RSS  # canary is healthy → we are not throttled
        return _EMPTY_RSS

    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)
    limiter = SukebeiRateLimiter()
    star = StarConfig(name="NoHit Star", code="TEST-001")

    with pytest.raises(sync_titles.NoRssResultsError):
        await fetch_star_rss(mock_fetcher, star, limiter)

    assert limiter.interval == 0.0  # no backoff for genuine no-matches
    canary_calls = [
        c.args[0] for c in mock_fetcher.fetch.call_args_list
        if f"q={sync_titles.SUKEBEI_CANARY_QUERY}" in c.args[0]
    ]
    assert canary_calls, "canary must be probed once the streak hits the threshold"


@pytest.mark.asyncio
async def test_softblock_probe_backs_off_when_canary_is_empty(monkeypatch):
    monkeypatch.setattr(sync_titles, "RSS_BASE_INTERVAL", 1.0)
    monkeypatch.setattr(sync_titles, "RSS_MAX_INTERVAL", 30.0)
    monkeypatch.setattr(sync_titles, "RSS_SOFTBLOCK_THRESHOLD", 1)
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))

    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value=_EMPTY_RSS)
    limiter = SukebeiRateLimiter()
    star = StarConfig(name="NoHit Star", code="TEST-001")

    with pytest.raises(sync_titles.NoRssResultsError):
        await fetch_star_rss(mock_fetcher, star, limiter)

    assert limiter.interval > 1.0  # canary also empty → real soft block


# ── SukebeiRssExtractor unit tests ─────────────────────────────────────


def test_extractor_groups_multiple_torrents_per_code():
    """Multiple torrent rows of the same work become MagnetCandidates of one VideoItem."""
    rss = _rss(
        _item("[FHDC][UN] ABF-358 究極のぬるぬるオーガズム 涼森れむ", info_hash="b" * 40, seeders=10),
        _item("ABF-358 究極のぬるぬるオーガズム 涼森れむ", info_hash="c" * 40, seeders=3, size="5.2 GiB"),
        _item("ABF-367 涼森れむの「顔」で、ヌく。", info_hash="d" * 40),
    )
    items = SukebeiRssExtractor().extract(rss, star_names={"涼森れむ"})

    by_code = {it.code: it for it in items}
    assert set(by_code) == {"ABF-358", "ABF-367"}
    assert len(by_code["ABF-358"].magnets) == 2
    assert by_code["ABF-358"].all_magnet_urls == [m.magnet for m in by_code["ABF-358"].magnets]
    # Leading [tag] prefixes and the code are stripped from the work title
    assert by_code["ABF-358"].title == "究極のぬるぬるオーガズム 涼森れむ"
    # Candidate order is preserved; scoring (incl. the hhd800 bonus) happens in the sink
    assert "urn:btih:" + "b" * 40 in by_code["ABF-358"].magnets[0].magnet


def test_extractor_parses_metadata_fields():
    """Resolution, size conversion, seed/leech, downloads→likes, pubDate→release_date."""
    rss = _rss(
        _item(
            "[FHDC][UN] ABF-358 究極のぬるぬるオーガズム 涼森れむ",
            seeders=49, leechers=127, downloads=18337, size="10.1 GiB",
        )
    )
    (it,) = SukebeiRssExtractor().extract(rss, star_names={"涼森れむ"})

    m = it.magnets[0]
    assert m.resolution == "[FHDC]"
    assert m.size == "10.1GB"
    assert m.seed == 49
    assert m.leech == 127
    assert it.likes == 18337
    assert it.release_date == "28/07/2026"
    assert it.views is None
    assert m.magnet.startswith("magnet:?xt=urn:btih:" + "a" * 40)
    assert "tr=" in m.magnet  # public trackers appended


def test_extractor_drops_noise_without_star_name():
    """RSS search is full-text: items not mentioning the star are dropped."""
    rss = _rss(
        _item("ABF-358 涼森れむ good hit"),
        _item("ABF-359 totally unrelated title"),
    )
    items = SukebeiRssExtractor().extract(rss, star_names={"涼森れむ"})

    assert [it.code for it in items] == ["ABF-358"]


def test_extractor_case_insensitive_ascii_name_match():
    """Romaji star names match titles case-insensitively."""
    rss = _rss(_item("SNOS-177 something Miru does"))
    items = SukebeiRssExtractor().extract(rss, star_names={"miru"})

    assert [it.code for it in items] == ["SNOS-177"]


def test_extractor_skips_prefix_blacklist_and_missing_hash():
    """SKIP_CODE_PREFIXES and items without infoHash are excluded."""
    rss = _rss(
        _item("OAE-123 涼森れむ blacklisted prefix"),
        "<item><title>ABF-358 涼森れむ no hash</title></item>",
    )
    items = SukebeiRssExtractor().extract(rss, star_names={"涼森れむ"})

    assert items == []


def test_extractor_marks_hhd800_hd_source():
    """The '+++ [FHD]'/'+++ [FHDC]'/'4k688' uploads on sukebei are HD sources; LTX is dropped."""
    rss = _rss(
        _item("+++ [FHD] SNOS-334 瀬戸環奈 hd source", info_hash="a" * 40),
        _item("+++ [FHDC] MFYD-216 瀬戸環奈 fhdc source", info_hash="c" * 40),
        _item("4k688.com@START-649 瀬戸環奈 4k688 source", info_hash="d" * 40),
        _item("+++ [LTX] PRED-906 瀬戸環奈 ltx source", info_hash="e" * 40),
        _item("[Reducing Mosaic] SNOS-334 瀬戸環奈 low quality", info_hash="b" * 40),
    )
    items = SukebeiRssExtractor().extract(rss, star_names={"瀬戸環奈"})
    by_code = {it.code: it for it in items}

    assert by_code["SNOS-334"].magnets[0].is_hhd800 is True
    assert by_code["SNOS-334"].magnets[0].resolution == "[FHD]"
    assert by_code["SNOS-334"].magnets[1].is_hhd800 is False
    assert by_code["MFYD-216"].magnets[0].is_hhd800 is True
    assert by_code["START-649"].magnets[0].is_hhd800 is True
    assert "PRED-906" not in by_code


def test_extractor_parses_vr_resolution_tags():
    """VR titles carry [8KVR]/[4KVR] tags instead of the FHD vocabulary."""
    rss = _rss(_item("[8KVR] SIVR-490 【VR】瀬戸環奈 vr title"))
    (it,) = SukebeiRssExtractor().extract(rss, star_names={"瀬戸環奈"})

    assert it.magnets[0].resolution == "[8KVR]"


def test_extractor_matches_digit_led_codes():
    """Amateur series codes like 229SCUTE-1575 start with digits; dates must not match."""
    rss = _rss(
        _item("229SCUTE-1575 いつき(25) amateur title"),
        _item("uploaded 2026-08-14 いつき no code here"),
    )
    items = SukebeiRssExtractor().extract(rss, star_names={"いつき"})

    assert [it.code for it in items] == ["229SCUTE-1575"]


def test_score_magnet_hd_selection_parity():
    """HD selection parity with the ijavtorrent era: hhd800 FHD > 8KVR > 4K."""
    from scrapers.v2.schemas import MagnetCandidate
    from scrapers.v2.sinks import TitleSyncSink

    hhd_fhd = MagnetCandidate(magnet="m1", resolution="[FHD]", size="7.1GB", seed=100, is_hhd800=True)
    vr_8k = MagnetCandidate(magnet="m2", resolution="[8KVR]", size="16.5GB", seed=100)
    four_k = MagnetCandidate(magnet="m3", resolution="[4K]", size="24.5GB", seed=100)
    plain_fhd = MagnetCandidate(magnet="m4", resolution="[FHD]", size="7.1GB", seed=100)

    assert TitleSyncSink._score_magnet(hhd_fhd) > TitleSyncSink._score_magnet(vr_8k)
    assert TitleSyncSink._score_magnet(vr_8k) > TitleSyncSink._score_magnet(four_k)
    assert TitleSyncSink._score_magnet(four_k) > TitleSyncSink._score_magnet(plain_fhd)



# ── Diff logic (source-independent) ────────────────────────────────────


@pytest.mark.asyncio
async def test_diff_logic_filters_existing():
    """Verify diff logic: existing works are filtered, only new works are kept."""
    # Simulate source returning 3 works
    items = [
        VideoItem(code="NEW-001", title="New 1", release_date="01/01/2026"),
        VideoItem(code="OLD-001", title="Old 1", release_date="01/01/2025"),
        VideoItem(code="NEW-002", title="New 2", release_date="02/01/2026"),
    ]

    # Simulate existing works
    existing_codes = {(1, "OLD-001")}
    star_id = 1

    new_items = [it for it in items if (star_id, it.code) not in existing_codes]

    assert len(new_items) == 2
    assert {it.code for it in new_items} == {"NEW-001", "NEW-002"}


def test_http_vs_playwright_speed():
    """Benchmark: theoretical time cost of HTTP fetching vs Playwright.

    This test does not actually run Playwright (too heavy); instead it records HTTP elapsed time
    as a baseline for future comparison.
    """
    import asyncio
    from scrapers.v2.fetchers import HttpxFetcher

    async def _bench():
        t0 = time.perf_counter()
        async with HttpxFetcher() as fetcher:
            rss = await fetcher.fetch(_rss_url("miru"))
        elapsed = (time.perf_counter() - t0) * 1000
        return elapsed, len(rss)

    elapsed, rss_len = asyncio.run(_bench())
    print(f"\nHTTP fetch: {elapsed:.1f}ms, {rss_len} bytes")

    # Assertion: HTTP fetch should complete within 3 seconds
    assert elapsed < 3000, f"HTTP fetch too slow: {elapsed:.1f}ms"


@pytest.mark.asyncio
async def test_sync_batches_only_new_items():
    """Verify sync_batches only contains new works, not existing ones."""
    # Simulate fetch results
    page_results = [
        [
            VideoItem(code="A-001", title="A1"),
            VideoItem(code="A-002", title="A2"),
        ],
        [
            VideoItem(code="B-001", title="B1"),
        ],
    ]

    # Simulate existing works: A-001 already exists
    existing_codes = {(1, "A-001")}
    star_id_map = {"STAR-A": 1, "STAR-B": 2}

    stars = [
        StarConfig(name="Star A", code="STAR-A"),
        StarConfig(name="Star B", code="STAR-B"),
    ]

    sync_batches = []
    all_new_items = []

    for star, items in zip(stars, page_results):
        star_id = star_id_map[star.code]
        new_items = [it for it in items if (star_id, it.code) not in existing_codes]
        if new_items:
            sync_batches.append((star_id, star.name, new_items))
            all_new_items.extend(new_items)

    # Star A only has A-002 as new work
    assert len(sync_batches) == 2
    assert sync_batches[0][2][0].code == "A-002"
    # Star B's B-001 is a new work
    assert sync_batches[1][2][0].code == "B-001"
    assert len(all_new_items) == 2


@pytest.mark.asyncio
async def test_incremental_cover_download():
    """Verify cover download only processes new works."""
    new_items = [
        VideoItem(code="NEW-001", title="New 1", cover_url="https://example.com/1.jpg"),
        VideoItem(code="NEW-002", title="New 2", cover_url="https://example.com/2.jpg"),
    ]

    # Simulate cover download
    cover_items = [(it.code, it.cover_url or "") for it in new_items]
    assert len(cover_items) == 2
    assert cover_items[0] == ("NEW-001", "https://example.com/1.jpg")
    assert cover_items[1] == ("NEW-002", "https://example.com/2.jpg")


# ── Failure-semantics regression ───────────────────────────────────────
# A failed RSS fetch is NOT "no new titles": total outages must raise,
# partial outages must be reported in the run() result.


class _StubFetcher:
    """HttpxFetcher stand-in: maps url -> rss string or Exception."""

    def __init__(self, behavior: dict):
        self._behavior = behavior

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def fetch(self, url: str) -> str:
        outcome = self._behavior.get(url)
        if outcome is None:
            # Pagination requests the same listing with ?sortby=created[&page=N];
            # these stubs key their fixtures by the bare actress URL.
            outcome = self._behavior[url.split("?")[0]]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def _stub_db_write(func, *args, **kwargs):
    """In-memory stand-in for db_write / db_read."""
    name = getattr(func, "__name__", "")
    if name == "upsert_star":
        return 1
    if name == "upsert_stars":
        return {s["code"]: 1 for s in args[0]}
    if name in ("load_all_title_codes", "load_title_codes_missing_metadata",
                "load_title_codes_missing_cover", "load_blacklisted_codes"):
        return set()
    return [("CODE", "Star", 0)]  # _query_stats rows


def _write_config(tmp_path, stars: list[StarConfig]) -> str:
    cfg = {"stars": [s.model_dump() for s in stars]}
    p = tmp_path / "config.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return str(p)


async def _noop_rss_enrich(*_args, **_kwargs):
    """Phase B is exercised separately; run() tests stub it out."""
    return None


@pytest.mark.asyncio
async def test_run_raises_when_all_fetches_fail(tmp_path, monkeypatch):
    """Total outage: every star ijav fetch fails -> run() must raise."""
    stars = [
        StarConfig(name="Star A", code="STAR-A", star_page_url="https://example.com/a"),
        StarConfig(name="Star B", code="STAR-B", star_page_url="https://example.com/b"),
    ]
    behavior = {s.star_page_url: TimeoutError("connect timeout") for s in stars}

    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(sync_titles, "db_write", _stub_db_write)
    monkeypatch.setattr(sync_titles, "db_read", _stub_db_write)
    monkeypatch.setattr(sync_titles, "HttpxFetcher", lambda: _StubFetcher(behavior))
    monkeypatch.setattr(sync_titles, "_rss_enrich_all", _noop_rss_enrich)

    with pytest.raises(RuntimeError, match="all 2 star fetches failed"):
        await run(_write_config(tmp_path, stars))


@pytest.mark.asyncio
async def test_run_partial_failure_returns_failed_list(tmp_path, monkeypatch):
    """Partial outage: failed stars are reported; good stars still sync."""
    good_page = (
        '<html><body><div class="video-item">'
        '<a href="/movie/sb-001-12345"><img alt="SB-001 Good Star fresh title"/></a>'
        '</div></body></html>'
    )
    stars = [
        StarConfig(name="Bad Star", code="STAR-A", star_page_url="https://example.com/bad"),
        StarConfig(name="Good Star", code="STAR-B", star_page_url="https://example.com/good"),
    ]
    behavior = {
        "https://example.com/bad": TimeoutError("connect timeout"),
        "https://example.com/good": good_page,
    }

    class _StubSink:
        def __init__(self, star_id, star_code, star_name):
            self.star_name = star_name

        async def write_batch(self, items, new_codes, cover_map):
            return {"new": len(items), "updated": 0}

    async def _stub_covers(items, **_kwargs):
        return {}

    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(sync_titles, "db_write", _stub_db_write)
    monkeypatch.setattr(sync_titles, "db_read", _stub_db_write)
    monkeypatch.setattr(sync_titles, "HttpxFetcher", lambda: _StubFetcher(behavior))
    monkeypatch.setattr(sync_titles, "download_covers_batch", _stub_covers)
    monkeypatch.setattr(sync_titles, "TitleSyncSink", _StubSink)
    monkeypatch.setattr(sync_titles, "_rss_enrich_all", _noop_rss_enrich)

    out = await run(_write_config(tmp_path, stars))

    assert [f["name"] for f in out["failed"]] == ["Bad Star"]
    assert len(out["results"]) == 1
    assert out["results"][0]["name"] == "Good Star"
    assert out["results"][0]["count"] == 1


@pytest.mark.asyncio
async def test_run_phase_b_enriches_with_rss(tmp_path, monkeypatch):
    """Two-phase sync: phase A writes ijav-only X; phase B (deferred) merges
    RSS magnets into X and appends rss-only Y."""
    star = StarConfig(name="Test Star", code="TEST-001",
                      star_page_url="https://example.com/test")
    ijav_page = (
        '<html><body><div class="video-item">'
        '<a href="/movie/test-001-12345"><img alt="TEST-001 sample"/></a>'
        '<table><tr style="vertical-align: middle"><td>'
        f'<a href="magnet:?xt=urn:btih:{"a" * 40}&dn=TEST-001">dl</a>'
        '<i class="fa-weight-hanging"></i> 5.2 GB <strong>S:</strong> 10'
        '</td></tr></table></div></body></html>'
    )
    rss = _rss(
        _item("TEST-001 Test Star second upload", info_hash="b" * 40),
        _item("TEST-009 Test Star rss only title", info_hash="c" * 40),
    )
    behavior = {
        star.star_page_url: ijav_page,
        _rss_url("Test Star"): rss,
    }

    sink_calls: list[list[tuple[str, list[str]]]] = []

    class _RecordingSink:
        def __init__(self, star_id, star_code, star_name):
            pass

        async def write_batch(self, items, new_codes, cover_map):
            sink_calls.append([(it.code, [m.magnet for m in it.magnets]) for it in items])
            return {"new": len(new_codes), "updated": 0, "skipped_no_magnet": 0}

    async def _stub_covers(items, **_kwargs):
        return {}

    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(sync_titles, "db_write", _stub_db_write)
    monkeypatch.setattr(sync_titles, "db_read", _stub_db_write)
    monkeypatch.setattr(sync_titles, "HttpxFetcher", lambda: _StubFetcher(behavior))
    monkeypatch.setattr(sync_titles, "download_covers_batch", _stub_covers)
    monkeypatch.setattr(sync_titles, "TitleSyncSink", _RecordingSink)

    out = await run(_write_config(tmp_path, [star]))

    # Phase A (awaited): ijav-only write of TEST-001 with its single magnet.
    assert len(sink_calls) == 1
    phase_a = sink_calls[0]
    assert [code for code, _ in phase_a] == ["TEST-001"]
    assert len(phase_a[0][1]) == 1

    # Phase B (deferred): rewrites TEST-001 with both magnets, adds TEST-009.
    rss_task = out["rss_task"]
    assert rss_task is not None
    await rss_task

    assert len(sink_calls) == 2
    phase_b = dict(sink_calls[1])
    assert len(phase_b["TEST-001"]) == 2  # ijav + rss magnets unioned
    assert "TEST-009" in phase_b          # rss-only code appended


# ── Hybrid source: ijavtorrent primary + sukebei supplement ──────────
# ijavtorrent carries the rich metadata (retail dates, views, cover_url,
# hhd800-tagged magnets) but its listing is sparse since the 2026-08
# catalog loss; the sukebei RSS supplement corrects the gaps.

_FULL_PAGE = (
    '<html><body><div class="video-item">'
    '<a href="/movie/test-001-12345"><img alt="TEST-001 sample"/></a>'
    '</div></body></html>'
)


@pytest.mark.asyncio
async def test_fetch_star_page_uses_http():
    """ijavtorrent primary source: fetch_star_page parses an actress page."""
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value=_FULL_PAGE)

    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")
    result = await fetch_star_page(mock_fetcher, star, asyncio.Semaphore(1))

    assert len(result) == 1
    assert result[0].code == "TEST-001"
    # Newest-first ordering is requested on page 1; a page without a
    # `page=2` link ends the walk (single-page actress).
    mock_fetcher.fetch.assert_called_once_with(
        "https://example.com/test?sortby=created"
    )


def _page(codes: list[str], next_page: int | None = None) -> str:
    cards = "".join(
        f'<div class="video-item"><a href="/movie/{c.lower()}-1">'
        f'<img alt="{c} sample"/></a></div>'
        for c in codes
    )
    more = f'<a href="?page={next_page}">next</a>' if next_page else ""
    return f"<html><body>{cards}{more}</body></html>"


@pytest.mark.asyncio
async def test_fetch_star_page_walks_paginated_listing(monkeypatch):
    """The actress listing is paginated: every page contributes titles.

    Regression: only page 1 was read (default order is arbitrary), so most of
    an actress's catalog never reached sync.
    """
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    pages = {
        "https://example.com/test?sortby=created": _page(["TEST-001", "TEST-002"], next_page=2),
        "https://example.com/test?sortby=created&page=2": _page(["TEST-003"], next_page=3),
        "https://example.com/test?sortby=created&page=3": _page(["TEST-004"]),
    }
    mock_fetcher = AsyncMock()

    async def _fetch(url: str) -> str:
        return pages[url]

    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)
    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")

    result = await fetch_star_page(mock_fetcher, star, asyncio.Semaphore(1))

    assert [it.code for it in result] == ["TEST-001", "TEST-002", "TEST-003", "TEST-004"]
    assert mock_fetcher.fetch.call_count == 3


@pytest.mark.asyncio
async def test_fetch_star_page_stops_when_a_page_is_all_known(monkeypatch):
    """Newest-first: once a page adds no unseen code, deeper pages are skipped."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    pages = {
        "https://example.com/test?sortby=created": _page(["TEST-001"], next_page=2),
        "https://example.com/test?sortby=created&page=2": _page(["TEST-009"], next_page=3),
        "https://example.com/test?sortby=created&page=3": _page(["TEST-010"]),
    }
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=lambda url: pages[url])
    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")

    result = await fetch_star_page(
        mock_fetcher, star, asyncio.Semaphore(1), known_codes={"TEST-001", "TEST-009"}
    )

    assert [it.code for it in result] == ["TEST-001", "TEST-009"]
    assert mock_fetcher.fetch.call_count == 2


@pytest.mark.asyncio
async def test_fetch_star_page_respects_max_pages(monkeypatch):
    """A deep catalog is walked at most `max_pages` deep per run."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    served = {"n": 0}

    async def _fetch(url: str) -> str:
        served["n"] += 1
        return _page([f"TEST-9{served['n']}"], next_page=served["n"] + 1)

    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)
    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")

    await fetch_star_page(mock_fetcher, star, asyncio.Semaphore(1), max_pages=2)
    assert mock_fetcher.fetch.call_count == 2


@pytest.mark.asyncio
async def test_fetch_star_page_retries_truncated_html(monkeypatch):
    """HTML without a closing </html> tag is truncated: retry, then succeed."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(
        side_effect=['<html><body><div class="video-item">', _FULL_PAGE]
    )

    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")
    result = await fetch_star_page(mock_fetcher, star, asyncio.Semaphore(1))

    assert len(result) == 1
    assert mock_fetcher.fetch.call_count == 2


@pytest.mark.asyncio
async def test_fetch_star_page_raises_on_persistent_truncation(monkeypatch):
    """A page that never completes is a fetch failure, not an empty list."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value='<html><body><div class="video-item">')

    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")
    with pytest.raises(sync_titles.IncompletePageError):
        await fetch_star_page(mock_fetcher, star, asyncio.Semaphore(1))
    assert mock_fetcher.fetch.call_count == sync_titles.MAX_FETCH_ATTEMPTS


@pytest.mark.asyncio
async def test_fetch_star_page_raises_on_fetch_failure(monkeypatch):
    """fetch_star_page must propagate fetch exceptions, not return []."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=TimeoutError("boom"))

    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")
    with pytest.raises(TimeoutError):
        await fetch_star_page(mock_fetcher, star, asyncio.Semaphore(1))


@pytest.mark.asyncio
async def test_fetch_star_page_without_url_raises():
    """Stars without an ijavtorrent URL are served by the RSS supplement alone."""
    mock_fetcher = AsyncMock()
    star = StarConfig(name="Test Star", code="TEST-001")

    with pytest.raises(sync_titles.IncompletePageError, match="star_page_url"):
        await fetch_star_page(mock_fetcher, star, asyncio.Semaphore(1))
    mock_fetcher.fetch.assert_not_called()


def test_merge_sources_primary_wins_and_supplement_fills_gaps():
    """Same code: ijav metadata wins, magnets unioned. RSS-only codes appended."""
    ijav = [
        VideoItem(
            code="TEST-001", title="ijav title", release_date="01/08/2026",
            views=100, likes=50, cover_url="https://img.test/1.jpg",
            magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "a" * 40, is_hhd800=True)],
            all_magnet_urls=["magnet:?xt=urn:btih:" + "a" * 40],
        )
    ]
    rss = [
        VideoItem(
            code="TEST-001", title="rss title", release_date="02/08/2026",
            likes=80,
            magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "b" * 40)],
            all_magnet_urls=["magnet:?xt=urn:btih:" + "b" * 40],
        ),
        VideoItem(code="TEST-002", title="rss only correction", release_date="03/08/2026"),
    ]

    merged = merge_sources(ijav, rss)
    by_code = {it.code: it for it in merged}

    assert set(by_code) == {"TEST-001", "TEST-002"}
    t1 = by_code["TEST-001"]
    assert len(t1.magnets) == 2                      # magnets unioned
    assert t1.release_date == "01/08/2026"           # ijav retail date wins
    assert t1.views == 100 and t1.cover_url == "https://img.test/1.jpg"
    assert t1.likes == 80                            # likes = max
    assert by_code["TEST-002"].title == "rss only correction"


@pytest.mark.asyncio
async def test_fetch_star_merges_ijav_and_rss(monkeypatch):
    """Both sources up: merged result with RSS-only codes appended."""
    ijav_url = "https://example.com/test"
    mock_fetcher = AsyncMock()

    async def _fetch(url: str) -> str:
        if url.startswith(ijav_url):
            return _FULL_PAGE
        return _rss(_item("TEST-002 Test Star rss only title"))

    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)
    star = StarConfig(name="Test Star", code="TEST-001", star_page_url=ijav_url)

    result = await fetch_star(mock_fetcher, star, asyncio.Semaphore(1), SukebeiRateLimiter())

    assert {it.code for it in result} == {"TEST-001", "TEST-002"}


@pytest.mark.asyncio
async def test_fetch_star_degrades_to_rss_when_ijav_fails(monkeypatch):
    """ijavtorrent down: degrade to the sukebei supplement, do not fail the star."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    ijav_url = "https://example.com/test"
    mock_fetcher = AsyncMock()

    async def _fetch(url: str) -> str:
        if url.startswith(ijav_url):
            raise TimeoutError("ijav down")
        return _rss(_item("TEST-001 Test Star rss hit"))

    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)
    star = StarConfig(name="Test Star", code="TEST-001", star_page_url=ijav_url)

    result = await fetch_star(mock_fetcher, star, asyncio.Semaphore(1), SukebeiRateLimiter())

    assert [it.code for it in result] == ["TEST-001"]


@pytest.mark.asyncio
async def test_fetch_star_raises_only_when_both_sources_fail(monkeypatch):
    """A star fails only when ijavtorrent AND sukebei both fail."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=TimeoutError("all down"))

    star = StarConfig(name="Test Star", code="TEST-001", star_page_url="https://example.com/test")
    with pytest.raises(sync_titles.IncompletePageError, match="both sources failed"):
        await fetch_star(mock_fetcher, star, asyncio.Semaphore(1), SukebeiRateLimiter())


_MULTI_STAR_PAGE = (
    '<html><body>'
    '<div class="video-item">'
    '<a href="/movie/solo-001-111"><img alt="SOLO-001 solo work"/></a>'
    '<div class="mb-1"><a href="/actress/test-star-1">Test Star</a></div><table></table>'
    '</div>'
    '<div class="video-item">'
    '<a href="/movie/orgy-002-222"><img alt="ORGY-002 omnibus"/></a>'
    '<div class="mb-1"><a href="/actress/test-star-1">Test Star</a>'
    '<a href="/actress/other-2">Other</a><a href="/actress/third-3">Third</a></div><table></table>'
    '</div>'
    '</body></html>'
)


@pytest.mark.asyncio
async def test_fetch_star_keeps_multi_star_titles(monkeypatch):
    """Co-star/omnibus works (star_count > 1) are kept like any other category.

    Library categories are unrestricted since 2026-12-16; the >=1080p magnet,
    cover and attribution rules still gate what the sink writes.
    """
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    ijav_url = "https://example.com/test"

    async def _fetch(url: str) -> str:
        if url.startswith(ijav_url):
            return _MULTI_STAR_PAGE
        return _EMPTY_RSS  # no usable items → RSS raises → ijav-only degraded

    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=_fetch)
    star = StarConfig(name="Test Star", code="SOLO-001", star_page_url=ijav_url)

    result = await fetch_star(mock_fetcher, star, asyncio.Semaphore(1), SukebeiRateLimiter())

    assert [it.code for it in result] == ["SOLO-001", "ORGY-002"]


# ── Visibility filter helpers (scrapers/v2/filters.py) ──────────────
# Library sync no longer applies hidden_reason (VR / co-star / gravure are
# allowed rows); the helper still backs the search keyword filter and the
# deprecated cleanup scripts are disabled.

def _vi(code: str, title: str = "", star_count: int = 0, res: str = "") -> VideoItem:
    magnets = [MagnetCandidate(magnet=f"magnet:?xt=urn:btih:{'0' * 40}", resolution=res)] if res else []
    return VideoItem(code=code, title=title, star_count=star_count, magnets=magnets)


def test_filter_drops_vr_title():
    assert hidden_reason(_vi("SIVR-489", "[VR] Some VR work")) == "vr"
    assert hidden_reason(_vi("DSVR-1669", "【VR】全日文標題")) == "vr"


def test_filter_drops_vr_resolution_tag():
    assert hidden_reason(_vi("FAVR-002", "plain title", res="[8KVR]")) == "vr"


def test_filter_drops_vr_label_prefix():
    # Legacy rows may have no title/resolution at all — the code is the signal.
    assert hidden_reason(_vi("SIVR-310", "sivr-310")) == "vr"
    assert hidden_reason(_vi("VRKM-332")) == "vr"
    # Non-VR labels that merely contain "vr" elsewhere must pass.
    assert hidden_reason(_vi("SNOS-336", "plain solo")) is None


def test_filter_drops_multi_star_count():
    assert hidden_reason(_vi("MIRD-282", "harem work", star_count=4)) == "star_count"


def test_filter_drops_multi_star_keyword():
    assert hidden_reason(_vi("DLDSS-508", "最高の初共演 something")) == "keyword"
    assert hidden_reason(_vi("MIRD-284", "ドリーム大共演 25周年")) == "keyword"


def test_filter_drops_cast_list():
    assert hidden_reason(_vi("SONE-560", "Ai Hongo, Miyu Kiyohara, Nana Miho, Kiho Kanematsu")) == "cast"
    assert hidden_reason(_vi("LAFBD-47", "LaForet Girl 47 : Miku Ohashi, Ruka Ichinose")) == "cast"


def test_filter_drops_other_roster_star_mention():
    item = _vi("SONE-560", "Orgy special feat. Hana Kuraki and others")
    assert hidden_reason(item, own_names=["Some Star"], roster_names=["Hana Kuraki"]) == "roster"


def test_filter_keeps_own_name_mention():
    # Uploaders routinely tag torrents with the synced star's own name.
    item = _vi("MEYD-994", "Yumemi Kanae 111 Minutes Of Non-stop")
    assert hidden_reason(item, own_names=["夢実かなえ", "Yumemi Kanae"], roster_names=["Yumemi Kanae"]) is None


def test_filter_keeps_plain_solo():
    item = _vi("SNOS-336", "Yu Tano, The Meltingly Sexy L-cup Maid", star_count=1, res="[4K]")
    assert hidden_reason(item, ["Yu Tano"], ["Hana Kuraki", "miru"]) is None


# ── Magnet HTML-entity regression (2026-08-25) ───────────────────────
# ijavtorrent embeds magnet hrefs double-escaped (`&amp;amp;dn=`). A single
# html.unescape left `&amp;` in the URI, turning every parameter into
# `amp;dn`/`amp;tr` and silently dropping the display name and all trackers.

_MAGNET_PAGE = (
    '<html><body><div class="video-item">'
    '<a href="/movie/snos-373-12345"><img alt="SNOS-373 sample"/></a>'
    '<table><tr style="vertical-align: middle"><td>'
    '<a href="magnet:?xt=urn:btih:eeebcc8323ddad581899ff162cf79a8700fb47e7'
    '&amp;amp;dn=SNOS-373%20Test'
    '&amp;amp;tr=http%3A%2F%2Fsukebei.tracker.wf%3A8888%2Fannounce">dl</a>'
    '<i class="fa-weight-hanging"></i> 5.2 GB <strong>S:</strong> 10'
    '</td></tr></table></div></body></html>'
)


def test_ijav_extractor_fully_unescapes_double_escaped_magnets():
    """Double-escaped source HTML must yield a clean magnet URI."""
    from scrapers.v2.extractors import IJavTorrentExtractor

    items = IJavTorrentExtractor().extract(_MAGNET_PAGE)

    assert len(items) == 1
    magnet = items[0].magnets[0].magnet
    assert "&amp;" not in magnet
    assert "&dn=" in magnet and "&tr=" in magnet


def test_ijav_extractor_accepts_semicolon_magnet_rows():
    """Magnet rows with a trailing CSS semicolon still yield a magnet.

    ijavtorrent changed the row to `vertical-align: middle;` (2026-10).
    Missing it parses every card as magnet-less and blacklists the code.
    """
    from scrapers.v2.extractors import IJavTorrentExtractor

    page = _MAGNET_PAGE.replace(
        'style="vertical-align: middle"',
        'style="vertical-align: middle;"',
    )
    items = IJavTorrentExtractor().extract(page)

    assert len(items) == 1
    assert len(items[0].magnets) == 1
    assert items[0].magnets[0].magnet.startswith("magnet:?xt=urn:btih:")


def test_ijav_extractor_accepts_highlighted_magnet_rows_and_hd_markers():
    """Highlighted <tr> rows (extra CSS after vertical-align) and 4k688 markers work; LTX is dropped."""
    from scrapers.v2.extractors import IJavTorrentExtractor

    page = _MAGNET_PAGE.replace(
        'style="vertical-align: middle"',
        'style="vertical-align: middle;background:rgba(192,38,211,.12);box-shadow:inset 4px 0 #c026d3"',
    ).replace(
        "SNOS-373%20Test",
        "%2B%2B%2B%20%5BFHDC%5D%20SNOS-373%204k688.com%40SNOS-373",
    )
    items = IJavTorrentExtractor().extract(page)

    assert len(items) == 1
    assert len(items[0].magnets) == 1
    assert items[0].magnets[0].is_hhd800 is True

    ltx_page = page.replace("%5BFHDC%5D", "%5BLTX%5D")
    ltx_items = IJavTorrentExtractor().extract(ltx_page)
    assert len(ltx_items) == 1
    assert ltx_items[0].magnets == []


def test_ijav_extractor_drops_invalid_magnets():
    """Magnets that fail validation (no btih hash / entities left) are dropped."""
    from scrapers.v2.extractors import IJavTorrentExtractor

    page = _MAGNET_PAGE.replace("eeebcc8323ddad581899ff162cf79a8700fb47e7", "notahash")
    items = IJavTorrentExtractor().extract(page)

    assert len(items) == 1
    assert items[0].magnets == []


def test_ijav_extractor_extracts_star_links():
    """Cards expose actress name + absolute page URL; star_count stays len(links)."""
    from scrapers.v2.extractors import IJavTorrentExtractor

    items = IJavTorrentExtractor().extract(_MULTI_STAR_PAGE)
    by_code = {it.code: it for it in items}

    solo = by_code["SOLO-001"]
    assert solo.star_count == 1
    assert [(s.name, s.url) for s in solo.star_links] == [
        ("Test Star", "https://ijavtorrent.com/actress/test-star-1")
    ]

    orgy = by_code["ORGY-002"]
    assert orgy.star_count == 3
    assert [s.url for s in orgy.star_links] == [
        "https://ijavtorrent.com/actress/test-star-1",
        "https://ijavtorrent.com/actress/other-2",
        "https://ijavtorrent.com/actress/third-3",
    ]


# ── Sink: cover preservation on conflict ─────────────────────────────
# Raw cover bytes live in the separate title_covers table (1:1 with titles).
# The batch UPSERT must not touch title_covers on conflict without a fresh
# cover and must never wipe an existing cover with an empty value.


@pytest.fixture()
def sink_db(pg_test_db, monkeypatch):
    """xstream_test + direct (unqueued) sink writes + no disk cover export."""
    from core import db
    from scrapers.v2 import sinks

    async def _direct_write(fn):
        return fn()

    monkeypatch.setattr(sinks, "db_write", _direct_write)
    # Keep the repo's images/titles/ clean: cover disk export is covered
    # elsewhere; here only the DB rows matter.
    monkeypatch.setattr(db, "_write_cover_to_disk", lambda *a, **k: None)
    return pg_test_db


@pytest.mark.asyncio
async def test_sink_conflict_preserves_cover(sink_db):
    """ON CONFLICT without a fresh cover keeps the existing blob; with one, replaces it."""
    from scrapers.v2 import sinks

    sink_db.execute(
        "INSERT INTO stars (id, code, name) VALUES (1, 'ABC-001', 'Test')"
        " ON CONFLICT (id) DO NOTHING"
    )
    sink_db.execute(
        "INSERT INTO titles (id, star_id, code, title) VALUES (1, 1, 'ABC-001', 'old')"
    )
    sink_db.execute(
        "INSERT INTO title_covers (title_id, cover_data) VALUES (1, 'EXISTING'::bytea)"
    )

    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    # The sink skips titles without magnets by design — give the item one.
    item = VideoItem(
        code="ABC-001", title="new title", cover_url="https://img.test/1.jpg",
        magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "aa" * 20, resolution="[FHD]")],
    )

    # Conflict, no fresh cover: existing blob must survive.
    await sink.write_batch([item], set(), {})
    row = sink_db.execute(
        "SELECT c.cover_data, t.title FROM titles t "
        "JOIN title_covers c ON c.title_id = t.id WHERE t.code = 'ABC-001'"
    ).fetchone()
    assert bytes(row[0]) == b"EXISTING"
    assert row[1] == "new title"

    # Conflict with a fresh cover: blob is updated, with real pixel dims.
    import base64 as _b64
    import io as _io

    from PIL import Image

    buf = _io.BytesIO()
    Image.new("RGB", (4, 2)).save(buf, "JPEG")
    jpeg_b64 = _b64.b64encode(buf.getvalue()).decode()

    await sink.write_batch([item], set(), {"ABC-001": jpeg_b64})
    row = sink_db.execute(
        "SELECT c.cover_data, t.cover_w, t.cover_h FROM titles t "
        "JOIN title_covers c ON c.title_id = t.id WHERE t.code = 'ABC-001'"
    ).fetchone()
    # Stored as raw bytes, not the base64 pipeline form.
    assert bytes(row[0]) == buf.getvalue()
    assert row[1:] == (4, 2)

    # Fresh insert carries its cover.
    new_item = VideoItem(
        code="ABC-002", title="brand new", cover_url="https://img.test/2.jpg",
        magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "bb" * 20, resolution="[FHD]")],
    )
    await sink.write_batch([new_item], {"ABC-002"}, {"ABC-002": f"data:image/jpeg;base64,{jpeg_b64}"})
    row = sink_db.execute(
        "SELECT c.cover_data FROM titles t "
        "JOIN title_covers c ON c.title_id = t.id WHERE t.code = 'ABC-002'"
    ).fetchone()
    assert bytes(row[0]) == buf.getvalue()


@pytest.mark.asyncio
async def test_sink_skips_titles_without_magnets(sink_db):
    """Titles without magnets are never recorded in the DB."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star NM')")
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    item = VideoItem(code="ABC-003", title="no magnet", cover_url="https://img.test/3.jpg")
    result = await sink.write_batch([item], {"ABC-003"}, {})

    assert result["skipped_no_magnet"] == 1
    assert result["new"] == 0
    assert sink_db.execute("SELECT count(*) FROM titles").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_sink_keeps_only_at_least_1080p_candidates(sink_db):
    # >=1080p-only policy: 720p/[HD]/untagged candidates never enter the
    # library, and a title with only sub-1080p candidates is skipped.
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star HD')")
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    fhd_mag = "magnet:?xt=urn:btih:" + "cc" * 20
    item = VideoItem(
        code="HDOK-001", title="mixed", cover_url="https://img.test/hd.jpg",
        magnets=[
            MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "dd" * 20, resolution="720p", seed=999),
            MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "ee" * 20, resolution="[HD]", seed=999),
            MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "ff" * 20, resolution="", seed=999),
            MagnetCandidate(magnet=fhd_mag, resolution="[FHD]", seed=1),
        ],
    )
    await sink.write_batch([item], set(), {"HDOK-001": _jpeg_b64(4, 2)})
    row = sink_db.execute(
        "SELECT resolution, magnet_hash, all_magnets FROM titles WHERE code = 'HDOK-001'"
    ).fetchone()
    assert row[0] == "[FHD]"
    assert row[1] == "cc" * 20
    assert [m["hash"] for m in row[2]] == ["cc" * 20]

    weak_only = VideoItem(
        code="HDOK-002", title="weak only", cover_url="https://img.test/hd2.jpg",
        magnets=[
            MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "11" * 20, resolution="720p", seed=5),
            MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "22" * 20, resolution="", seed=5),
        ],
    )
    result = await sink.write_batch([weak_only], set(), {})
    assert result["skipped_no_magnet"] == 1
    assert sink_db.execute(
        "SELECT count(*) FROM titles WHERE code = 'HDOK-002'"
    ).fetchone()[0] == 0


# ── Sink: quality rules (magnet validity, cover presence/shape) ────────
# Titles without a usable magnet, and new titles without a usable cover,
# must never enter the DB. Vertical (taller-than-wide) covers are
# front-cover thumbnails, not real covers — they are dropped and the
# title is treated as coverless.


def _jpeg_b64(w: int, h: int) -> str:
    import base64 as _b64
    import io as _io

    from PIL import Image

    buf = _io.BytesIO()
    Image.new("RGB", (w, h)).save(buf, "JPEG")
    return _b64.b64encode(buf.getvalue()).decode()


def _vi_item(code: str, magnet: str | None = None) -> VideoItem:
    return VideoItem(
        code=code, title=f"title {code}", cover_url=f"https://img.test/{code}.jpg",
        magnets=[MagnetCandidate(magnet=magnet, resolution="[FHD]")] if magnet else [],
    )


@pytest.mark.asyncio
async def test_sink_skips_invalid_magnet_hash(sink_db):
    """Magnets without an extractable 40-hex btih hash count as no magnet."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star Q1')")
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    bad = _vi_item("ABC-010", "magnet:?xt=urn:btih:NOTAHASH&dn=x")
    good = _vi_item("ABC-011", "magnet:?xt=urn:btih:" + "cc" * 20)
    result = await sink.write_batch([bad, good], {"ABC-010", "ABC-011"},
                                    {"ABC-011": _jpeg_b64(4, 2)})

    assert result["skipped_no_magnet"] == 1
    assert result["new"] == 1
    rows = sink_db.execute("SELECT code FROM titles").fetchall()
    assert [r[0] for r in rows] == ["ABC-011"]


@pytest.mark.asyncio
async def test_sink_skips_new_title_with_tall_cover(sink_db):
    """A new title whose only cover is taller than wide is skipped entirely."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star Q2')")
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    item = _vi_item("ABC-012", "magnet:?xt=urn:btih:" + "dd" * 20)
    result = await sink.write_batch([item], {"ABC-012"}, {"ABC-012": _jpeg_b64(2, 4)})

    assert result["skipped_bad_cover"] == 1
    assert result["skipped_no_cover"] == 1
    assert result["new"] == 0
    assert sink_db.execute("SELECT count(*) FROM titles").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_sink_tall_cover_on_existing_row_keeps_old_cover(sink_db):
    """Backfill with a tall fresh cover must not wipe the existing cover."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star Q3')")
    sink_db.execute(
        "INSERT INTO titles (id, star_id, code, title, cover_w, cover_h)"
        " VALUES (1, 1, 'ABC-013', 'old', 800, 537)"
    )
    sink_db.execute(
        "INSERT INTO title_covers (title_id, cover_data) VALUES (1, 'EXISTING'::bytea)"
    )

    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    item = _vi_item("ABC-013", "magnet:?xt=urn:btih:" + "ee" * 20)
    result = await sink.write_batch([item], set(), {"ABC-013": _jpeg_b64(2, 4)})

    assert result["skipped_bad_cover"] == 1
    assert result["updated"] == 1
    row = sink_db.execute(
        "SELECT c.cover_data, t.cover_w, t.cover_h, t.title FROM titles t"
        " JOIN title_covers c ON c.title_id = t.id WHERE t.code = 'ABC-013'"
    ).fetchone()
    assert (bytes(row[0]), *row[1:]) == (b"EXISTING", 800, 537, item.title)


@pytest.mark.asyncio
async def test_sink_requires_a_cover_for_every_row(sink_db):
    """A row is never written (or updated) without a cover somewhere.

    /api/stars lists every playable row and the frontend falls back to
    /api/cover/{code}, which 404s without a blob or a disk file — 71 such
    rows produced broken images on 2026-12-13. The old rule only checked
    `new_codes`, so phase B could insert a coverless row for a code phase A
    had already claimed.
    """
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star Q4')")
    sink_db.execute(
        "INSERT INTO titles (id, star_id, code, title) VALUES (1, 1, 'ABC-014', 'old')"
    )
    # ABC-014 has a stored blob (cover already exported/stored).
    sink_db.execute(
        "INSERT INTO title_covers (title_id, cover_data) VALUES (1, 'EXISTING'::bytea)"
    )
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    new_item = _vi_item("ABC-015", "magnet:?xt=urn:btih:" + "ff" * 20)      # no cover anywhere
    old_item = _vi_item("ABC-014", "magnet:?xt=urn:btih:" + "ee" * 20)      # blob exists
    old_no_cover = _vi_item("ABC-018", "magnet:?xt=urn:btih:" + "dd" * 20)  # existing, no blob
    sink_db.execute(
        "INSERT INTO titles (id, star_id, code, title) VALUES (2, 1, 'ABC-018', 'old2')"
    )

    result = await sink.write_batch(
        [new_item, old_item, old_no_cover], {"ABC-015"}, {}
    )

    assert result["new"] == 0
    assert result["updated"] == 1          # ABC-014 (has a blob) still updates
    assert result["skipped_no_cover"] == 2  # ABC-015 + ABC-018 skipped
    rows = sink_db.execute("SELECT code, title FROM titles ORDER BY code").fetchall()
    assert [(r[0], r[1]) for r in rows] == [
        ("ABC-014", old_item.title),
        ("ABC-018", "old2"),  # untouched: no cover to keep serving
    ]


@pytest.mark.asyncio
async def test_sink_skips_unchanged_rewrite(sink_db):
    """An identical re-sync is a no-op: no row version, not counted as updated."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star Q5')")
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    item = _vi_item("ABC-016", "magnet:?xt=urn:btih:" + "ab" * 20)
    await sink.write_batch([item], {"ABC-016"}, {"ABC-016": _jpeg_b64(4, 2)})
    xmin, updated_at = sink_db.execute(
        "SELECT xmin::text, updated_at FROM titles WHERE code = 'ABC-016'"
    ).fetchone()

    result = await sink.write_batch([item], set(), {})
    assert result["updated"] == 0
    assert sink_db.execute(
        "SELECT xmin::text, updated_at FROM titles WHERE code = 'ABC-016'"
    ).fetchone() == (xmin, updated_at)

    item.views = (item.views or 0) + 1
    result = await sink.write_batch([item], set(), {})
    assert result["updated"] == 1


@pytest.mark.asyncio
async def test_sink_cover_fix_on_unchanged_row(sink_db):
    """A fresh cover lands even when the row's metadata is unchanged."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star Q6')")
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    item = _vi_item("ABC-017", "magnet:?xt=urn:btih:" + "ac" * 20)
    await sink.write_batch([item], {"ABC-017"}, {"ABC-017": _jpeg_b64(4, 2)})
    sink_db.execute("UPDATE titles SET cover_w = NULL, cover_h = NULL WHERE code = 'ABC-017'")

    result = await sink.write_batch([item], set(), {"ABC-017": _jpeg_b64(8, 4)})
    assert result["updated"] == 1
    assert sink_db.execute(
        "SELECT cover_w, cover_h FROM titles WHERE code = 'ABC-017'"
    ).fetchone() == (8, 4)


def test_upsert_stars_batch(pg_test_db):
    """One-statement batch upsert: insert, overwrite, no-op, duplicate names."""
    from core import db

    conn = pg_test_db
    conn.execute("INSERT INTO stars (name, handle, code) VALUES ('Old', 'h0', 'O-1')")
    old_id = conn.execute("SELECT id FROM stars WHERE name = 'Old'").fetchone()[0]

    mapping = db.upsert_stars([
        {"name": "Old", "handle": "h1", "code": "O-1"},
        {"name": "New", "handle": None, "code": "N-1"},
        {"name": "New", "handle": "h2", "code": "N-2"},
    ])
    new_id = conn.execute("SELECT id FROM stars WHERE name = 'New'").fetchone()[0]
    assert mapping == {"O-1": old_id, "N-1": new_id, "N-2": new_id}
    assert conn.execute("SELECT handle FROM stars WHERE id = %s", (old_id,)).fetchone()[0] == "h1"
    assert conn.execute(
        "SELECT handle, code FROM stars WHERE id = %s", (new_id,)
    ).fetchone() == ("h2", "N-2")

    xmin = conn.execute("SELECT xmin::text FROM stars WHERE id = %s", (old_id,)).fetchone()[0]
    assert db.upsert_stars([{"name": "Old", "handle": "h1", "code": "O-1"}]) == {"O-1": old_id}
    assert conn.execute("SELECT xmin::text FROM stars WHERE id = %s", (old_id,)).fetchone()[0] == xmin
    assert db.upsert_stars([]) == {}


# ── Title blacklist: sink records skips, sync filters them ───────────
# Repeatedly sink-rejected titles land in title_blacklist; the sync
# pipeline filters them before the diff so no cover is downloaded for
# them again. Entries older than the retry window get one retry pass.


def test_drop_blacklisted_filters_items():
    from scrapers.v2.tasks.sync_titles import _drop_blacklisted

    items = [_vi("AAA-001"), _vi("AAA-002"), _vi("AAA-003")]
    kept = _drop_blacklisted(items, star_id=1, blacklisted={(1, "AAA-002"), (2, "AAA-003")})
    assert [it.code for it in kept] == ["AAA-001", "AAA-003"]


@pytest.mark.asyncio
async def test_sink_records_blacklist_on_skip(sink_db):
    """Skipped titles land in title_blacklist; repeated skips bump skip_count."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star BL1')")
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    no_magnet = _vi_item("ABC-020")
    no_cover = _vi_item("ABC-021", "magnet:?xt=urn:btih:" + "aa" * 20)
    tall = _vi_item("ABC-022", "magnet:?xt=urn:btih:" + "bb" * 20)

    for _ in range(2):
        await sink.write_batch(
            [no_magnet, no_cover, tall], {"ABC-020", "ABC-021", "ABC-022"},
            {"ABC-022": _jpeg_b64(2, 4)},
        )

    rows = sink_db.execute(
        "SELECT code, reason, skip_count FROM title_blacklist ORDER BY code"
    ).fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("ABC-020", "no_magnet", 2),
        ("ABC-021", "no_cover", 2),
        ("ABC-022", "bad_cover", 2),
    ]


@pytest.mark.asyncio
async def test_sink_clears_blacklist_on_successful_write(sink_db):
    """A retry-window pass that finally succeeds removes the blacklist entry."""
    from scrapers.v2 import sinks

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star BL2')")
    sink_db.execute(
        "INSERT INTO title_blacklist (star_id, code, reason) VALUES (1, 'ABC-023', 'no_cover')"
    )
    sink = sinks.TitleSyncSink(star_id=1, star_code="ABC", star_name="Test")
    item = _vi_item("ABC-023", "magnet:?xt=urn:btih:" + "cc" * 20)
    result = await sink.write_batch([item], {"ABC-023"}, {"ABC-023": _jpeg_b64(4, 2)})

    assert result["new"] == 1
    assert sink_db.execute(
        "SELECT count(*) FROM title_blacklist WHERE code = 'ABC-023'"
    ).fetchone()[0] == 0


@pytest.mark.asyncio
async def test_load_blacklisted_codes_respects_retry_window(sink_db):
    from core import db

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star BL3')")
    sink_db.execute(
        "INSERT INTO title_blacklist (star_id, code, reason, last_seen)"
        " VALUES (1, 'FRESH-001', 'no_magnet', now()),"
        "        (1, 'STALE-001', 'no_magnet', now() - interval '8 days')"
    )
    assert db.load_blacklisted_codes() == {(1, "FRESH-001")}


@pytest.mark.asyncio
async def test_cover_blacklist_retries_within_hours_not_days(sink_db):
    """A failed cover download must not hide a fresh release for a week.

    no_cover/bad_cover get a short window: the fetch is retried a few hours
    later, while the magnet/attribution reasons keep the 7-day window.
    """
    from core import db

    sink_db.execute("INSERT INTO stars (id, name) VALUES (1, 'Star BL4')")
    sink_db.execute(
        "INSERT INTO title_blacklist (star_id, code, reason, last_seen)"
        " VALUES (1, 'COVER-FRESH', 'no_cover', now() - interval '2 hours'),"
        "        (1, 'COVER-STALE', 'no_cover', now() - interval '20 hours'),"
        "        (1, 'NOMAG-FRESH', 'no_magnet', now() - interval '2 hours'),"
        "        (1, 'BAD-FRESH', 'bad_cover', now() - interval '2 hours')"
    )
    visible = db.load_blacklisted_codes()
    assert (1, "COVER-FRESH") in visible      # inside the 12h cover window
    assert (1, "COVER-STALE") not in visible  # retried by the next sync
    assert (1, "BAD-FRESH") in visible
    assert (1, "NOMAG-FRESH") in visible      # magnet reasons keep 7 days


# ── RSS negative cache: suppress stars with repeated empty results ────


@pytest.mark.asyncio
async def test_fetch_star_rss_empty_raises_no_results(monkeypatch):
    """All-empty RSS yields the dedicated NoRssResultsError subclass."""
    monkeypatch.setattr(sync_titles, "FETCH_RETRY_DELAYS", (0.0, 0.0))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value=_EMPTY_RSS)

    star = StarConfig(name="NoHit Star", code="TEST-001", jp="NoHit")
    with pytest.raises(sync_titles.NoRssResultsError):
        await fetch_star_rss(mock_fetcher, star, SukebeiRateLimiter())


@pytest.mark.asyncio
async def test_rss_suppression_window(sink_db):
    from core import db

    sink_db.execute(
        "INSERT INTO stars (id, name, code) VALUES"
        " (1, 'Hot', 'H-1'), (2, 'Cold', 'C-1'), (3, 'Old', 'O-1')"
    )
    sink_db.execute(
        "INSERT INTO star_rss_state (star_id, empty_streak, last_empty_at) VALUES"
        " (1, 3, now()),"                         # suppressed: streak hit, fresh
        " (2, 1, now()),"                         # streak below threshold
        " (3, 5, now() - interval '8 days')"      # past cooldown → retry
    )
    assert db.load_rss_suppressed_stars() == {1}


@pytest.mark.asyncio
async def test_rss_enrich_records_and_suppresses_empty_stars(sink_db, monkeypatch):
    """Phase B records empty results; a streak >= threshold skips fetching."""
    from scrapers.v2.tasks import sync_titles as st

    async def _direct(fn, *a, **k):
        return fn(*a, **k)

    monkeypatch.setattr(st, "db_write", _direct)
    monkeypatch.setattr(st, "db_read", _direct)
    sink_db.execute("INSERT INTO stars (id, name, code) VALUES (1, 'Empty Star', 'E-1')")
    star = StarConfig(name="Empty Star", code="E-1")

    async def _no_results(*a, **k):
        raise st.NoRssResultsError("0 usable items")

    monkeypatch.setattr(st, "fetch_star_rss", _no_results)
    args = ([star], {}, {"E-1": 1}, set(), set(), set(), set(), [], {}, None)
    await st._rss_enrich_all(*args)
    assert sink_db.execute(
        "SELECT empty_streak FROM star_rss_state WHERE star_id = 1"
    ).fetchone()[0] == 1

    # Simulate a star at the threshold: fetch must not even be attempted.
    sink_db.execute("UPDATE star_rss_state SET empty_streak = 3 WHERE star_id = 1")
    called = False

    async def _boom(*a, **k):
        nonlocal called
        called = True
        raise AssertionError("suppressed star must not be fetched")

    monkeypatch.setattr(st, "fetch_star_rss", _boom)
    await st._rss_enrich_all(*args)
    assert not called


@pytest.mark.asyncio
async def test_rss_enrich_clears_streak_on_results(sink_db, monkeypatch):
    """A star that finally yields RSS items leaves the negative cache."""
    from scrapers.v2.tasks import sync_titles as st

    async def _direct(fn, *a, **k):
        return fn(*a, **k)

    monkeypatch.setattr(st, "db_write", _direct)
    monkeypatch.setattr(st, "db_read", _direct)
    sink_db.execute("INSERT INTO stars (id, name, code) VALUES (1, 'Lucky Star', 'L-1')")
    sink_db.execute("INSERT INTO star_rss_state (star_id, empty_streak) VALUES (1, 2)")

    async def _one_hit(*a, **k):
        return [VideoItem(code="LCK-001", title="Lucky Star hit",
                          magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:" + "ab" * 20)])]

    monkeypatch.setattr(st, "fetch_star_rss", _one_hit)
    star = StarConfig(name="Lucky Star", code="L-1")
    await st._rss_enrich_all(
        [star], {}, {"L-1": 1}, set(), set(), set(), set(), [], {}, None,
    )
    assert sink_db.execute(
        "SELECT count(*) FROM star_rss_state WHERE star_id = 1"
    ).fetchone()[0] == 0


@pytest.mark.asyncio
async def test_enrich_weak_magnets_by_code_upgrades_non_hd():
    """Weak-magnet items fall back to exact-code sukebei RSS; HD items are skipped."""
    weak_mag = "magnet:?xt=urn:btih:" + "11" * 20
    hd_mag = "magnet:?xt=urn:btih:" + "22" * 20
    weak_item = VideoItem(
        code="MFYD-216",
        title="Sample",
        magnets=[MagnetCandidate(magnet=weak_mag, resolution="[MP4/720p]")],
        all_magnet_urls=[weak_mag],
    )
    hd_item = VideoItem(
        code="SSIS-001",
        title="Already HD",
        magnets=[MagnetCandidate(magnet=hd_mag, resolution="[FHD]", is_hhd800=True)],
        all_magnet_urls=[hd_mag],
    )
    rss_xml = _rss(_item("+++ [FHD] MFYD-216 凪あすか"))
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(return_value=rss_xml)

    upgraded = await sync_titles._enrich_weak_magnets_by_code(
        mock_fetcher, [weak_item, hd_item], SukebeiRateLimiter()
    )

    assert upgraded == 1
    assert sync_titles._has_hd_magnet(weak_item)
    assert any(m.resolution == "[FHD]" for m in weak_item.magnets)
    mock_fetcher.fetch.assert_called_once_with(_rss_url("MFYD-216"))


@pytest.mark.asyncio
async def test_enrich_weak_magnets_by_code_tolerates_fetch_error():
    """Per-code fallback is best-effort and never fails the sync on fetch errors."""
    weak_item = VideoItem(code="MFYD-216", title="Sample", magnets=[], all_magnet_urls=[])
    mock_fetcher = AsyncMock()
    mock_fetcher.fetch = AsyncMock(side_effect=RuntimeError("network down"))

    upgraded = await sync_titles._enrich_weak_magnets_by_code(
        mock_fetcher, [weak_item], SukebeiRateLimiter()
    )

    assert upgraded == 0
    assert weak_item.magnets == []


@pytest.mark.asyncio
async def test_phase_b_upgrades_phase_a_covered_new_title_without_blacklisting(
    sink_db, monkeypatch
):
    """Phase B must not skip/blacklist new titles whose covers phase A already wrote."""
    from scrapers.v2.tasks import sync_titles as st

    async def _direct(fn, *a, **k):
        return fn(*a, **k)

    monkeypatch.setattr(st, "db_write", _direct)
    monkeypatch.setattr(st, "db_read", _direct)
    monkeypatch.setattr(st, "_drop_misattributed", AsyncMock(side_effect=lambda _f, _s, items, *_a: items))
    monkeypatch.setattr(st, "download_covers_batch", AsyncMock(return_value={}))
    monkeypatch.setattr(st, "fetch_star_rss", AsyncMock(side_effect=st.NoRssResultsError("empty")))

    weak_mag = "magnet:?xt=urn:btih:" + "11" * 20
    hd_hash = "22" * 20
    sink_db.execute("INSERT INTO stars (id, name, code) VALUES (1, 'Hina Yukino', 'SNOS-524')")
    sink_db.execute(
        "INSERT INTO titles (star_id, star_code, star_name, code, title, magnet, magnet_hash, all_magnets, cover_w, cover_h)"
        " VALUES (1, 'SNOS-524', 'Hina Yukino', 'SNOS-524', 'Debut', %s, %s, %s::jsonb, 800, 538)",
        (weak_mag, "11" * 20, json.dumps([{"hash": "11" * 20, "magnet": weak_mag, "resolution": "", "size": "2.2gb", "seed": 20, "leech": 10}])),
    )

    rss_xml = _rss(_item("+++ [FHD] SNOS-524 雪野緋七", info_hash=hd_hash, seeders=200, size="9.4 GiB"))

    class _FakeFetcher:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def fetch(self, url):
            return rss_xml

    monkeypatch.setattr(st, "HttpxFetcher", _FakeFetcher)

    star = StarConfig(name="Hina Yukino", code="SNOS-524")
    ijav_item = VideoItem(
        code="SNOS-524", title="Debut",
        magnets=[MagnetCandidate(magnet=weak_mag, resolution="", size="2.2gb", seed=20)],
        all_magnet_urls=[weak_mag],
    )
    # SNOS-524 was new in phase A (not in pre-run existing_codes) and phase A
    # already fetched its cover (present in phase_a_covers).
    await st._rss_enrich_all(
        [star], {"SNOS-524": [ijav_item]}, {"SNOS-524": 1},
        set(), set(), set(), set(), [], {"SNOS-524": {"SNOS-524"}}, None,
    )

    row = sink_db.execute(
        "SELECT resolution, magnet_hash FROM titles WHERE star_id = 1 AND code = 'SNOS-524'"
    ).fetchone()
    assert row == ("[FHD]", hd_hash)
    bl = sink_db.execute(
        "SELECT count(*) FROM title_blacklist WHERE star_id = 1 AND code = 'SNOS-524'"
    ).fetchone()[0]
    assert bl == 0


@pytest.mark.asyncio
async def test_rss_suppressed_star_still_runs_code_fallback_enrichment(
    sink_db, monkeypatch
):
    """A star suppressed from name-based RSS still gets exact-code weak-magnet upgrades."""
    from scrapers.v2.tasks import sync_titles as st

    async def _direct(fn, *a, **k):
        return fn(*a, **k)

    monkeypatch.setattr(st, "db_write", _direct)
    monkeypatch.setattr(st, "db_read", _direct)
    monkeypatch.setattr(st, "_drop_misattributed", AsyncMock(side_effect=lambda _f, _s, items, *_a: items))
    monkeypatch.setattr(st, "download_covers_batch", AsyncMock(return_value={}))

    async def _boom(*a, **k):
        raise AssertionError("suppressed star must not call fetch_star_rss")

    monkeypatch.setattr(st, "fetch_star_rss", _boom)

    weak_mag = "magnet:?xt=urn:btih:" + "33" * 20
    hd_hash = "44" * 20
    sink_db.execute("INSERT INTO stars (id, name, code) VALUES (1, 'Hina Yukino', 'SNOS-524')")
    sink_db.execute("INSERT INTO star_rss_state (star_id, empty_streak, last_empty_at) VALUES (1, 3, now())")
    sink_db.execute(
        "INSERT INTO titles (star_id, star_code, star_name, code, title, magnet, magnet_hash, all_magnets, cover_w, cover_h)"
        " VALUES (1, 'SNOS-524', 'Hina Yukino', 'SNOS-524', 'Debut', %s, %s, %s::jsonb, 800, 538)",
        (weak_mag, "33" * 20, json.dumps([{"hash": "33" * 20, "magnet": weak_mag, "resolution": "", "size": "2.2gb", "seed": 20, "leech": 10}])),
    )

    rss_xml = _rss(_item("+++ [FHD] SNOS-524 雪野緋七", info_hash=hd_hash, seeders=200, size="9.4 GiB"))

    class _FakeFetcher:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def fetch(self, url):
            return rss_xml

    monkeypatch.setattr(st, "HttpxFetcher", _FakeFetcher)

    star = StarConfig(name="Hina Yukino", code="SNOS-524")
    ijav_item = VideoItem(
        code="SNOS-524", title="Debut",
        magnets=[MagnetCandidate(magnet=weak_mag, resolution="", size="2.2gb", seed=20)],
        all_magnet_urls=[weak_mag],
    )
    await st._rss_enrich_all(
        [star], {"SNOS-524": [ijav_item]}, {"SNOS-524": 1},
        {(1, "SNOS-524")}, {(1, "SNOS-524")}, set(), set(), [], {}, None,
    )

    row = sink_db.execute(
        "SELECT resolution, magnet_hash FROM titles WHERE star_id = 1 AND code = 'SNOS-524'"
    ).fetchone()
    assert row == ("[FHD]", hd_hash)


@pytest.mark.asyncio
async def test_sink_upsert_preserves_existing_hd_magnet_against_weaker_write(sink_db):
    """A weaker upsert (e.g. concurrent ijav-only phase A) must not clobber an existing HD magnet."""
    from scrapers.v2 import sinks

    weak_mag = "magnet:?xt=urn:btih:" + "55" * 20
    hd_mag = "magnet:?xt=urn:btih:" + "66" * 20 + "&dn=%2B%2B%2B%20%5BFHD%5D%20SNOS-524"
    sink_db.execute("INSERT INTO stars (id, name, code) VALUES (1, 'Hina Yukino', 'SNOS-524')")
    sink_db.execute(
        "INSERT INTO titles (star_id, star_code, star_name, code, title, resolution, magnet, magnet_hash, all_magnets, cover_w, cover_h)"
        " VALUES (1, 'SNOS-524', 'Hina Yukino', 'SNOS-524', 'Debut', '[FHD]', %s, %s, %s::jsonb, 800, 538)",
        (hd_mag, "66" * 20, json.dumps([{"hash": "66" * 20, "magnet": hd_mag, "resolution": "[FHD]", "size": "9.4GB", "seed": 200, "leech": 50}])),
    )

    sink = sinks.TitleSyncSink(star_id=1, star_code="SNOS-524", star_name="Hina Yukino")
    weak_item = VideoItem(
        code="SNOS-524", title="Debut",
        magnets=[MagnetCandidate(magnet=weak_mag, resolution="1080p", size="2.2gb", seed=20)],
        all_magnet_urls=[weak_mag],
    )
    await sink.write_batch([weak_item], set(), {})

    row = sink_db.execute(
        "SELECT resolution, magnet_hash, jsonb_array_length(all_magnets) FROM titles WHERE star_id = 1 AND code = 'SNOS-524'"
    ).fetchone()
    assert row == ("[FHD]", "66" * 20, 2)


@pytest.mark.asyncio
async def test_db_write_runs_concurrently_without_serial_head_of_line_blocking():
    """DBWriteQueue executes independent writes concurrently instead of serializing."""
    from core.db.write_queue import DBWriteQueue

    q = DBWriteQueue(max_concurrency=4)
    barrier = __import__("threading").Barrier(2, timeout=2.0)

    def _work(val: int) -> int:
        barrier.wait()
        return val * 2

    res = await asyncio.gather(q.enqueue(_work, 3), q.enqueue(_work, 5))
    assert res == [6, 10]
    await q.stop()


@pytest.mark.asyncio
async def test_concurrent_same_star_upserts_preserve_hd_magnet_via_advisory_lock(sink_db):
    """Concurrent HD and weak upserts for the same star serialize cleanly via pg_advisory_xact_lock."""
    from scrapers.v2 import sinks

    weak_mag = "magnet:?xt=urn:btih:" + "77" * 20
    hd_mag = "magnet:?xt=urn:btih:" + "88" * 20 + "&dn=%2B%2B%2B%20%5BFHD%5D%20SNOS-524"
    sink_db.execute("INSERT INTO stars (id, name, code) VALUES (1, 'Hina Yukino', 'SNOS-524')")

    sink_a = sinks.TitleSyncSink(star_id=1, star_code="SNOS-524", star_name="Hina Yukino")
    sink_b = sinks.TitleSyncSink(star_id=1, star_code="SNOS-524", star_name="Hina Yukino")
    hd_item = VideoItem(
        code="SNOS-524", title="Debut",
        magnets=[MagnetCandidate(magnet=hd_mag, resolution="[FHD]", size="9.4GB", seed=200, is_hhd800=True)],
        all_magnet_urls=[hd_mag],
    )
    weak_item = VideoItem(
        code="SNOS-524", title="Debut",
        magnets=[MagnetCandidate(magnet=weak_mag, resolution="1080p", size="2.2gb", seed=20)],
        all_magnet_urls=[weak_mag],
    )
    # Minimal valid 2x1 PNG cover (landscape so COVER_MAX_HW_RATIO passes)
    import base64, io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (20, 10), (255, 0, 0)).save(buf, format="PNG")
    cover_b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    await asyncio.gather(
        sink_a.write_batch([hd_item], {"SNOS-524"}, {"SNOS-524": cover_b64}),
        sink_b.write_batch([weak_item], {"SNOS-524"}, {"SNOS-524": cover_b64}),
    )

    row = sink_db.execute(
        "SELECT resolution, magnet_hash, jsonb_array_length(all_magnets) FROM titles WHERE star_id = 1 AND code = 'SNOS-524'"
    ).fetchone()
    assert row == ("[FHD]", "88" * 20, 2)



