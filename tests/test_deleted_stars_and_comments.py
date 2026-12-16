"""Regression tests for deleted_stars replay & title_comments danmaku."""

from __future__ import annotations

import pytest

from core.db.comments import add_comment, delete_comment, list_comments, list_comments_batch
from core.db.deleted_stars import (
    get_deleted_star,
    list_deleted_stars,
    mark_deleted_star_restored,
    purge_deleted_star_entry,
    record_deleted_star,
)


def test_deleted_stars_lifecycle(pg_test_db):
    """Recording, listing, searching, restoring, and purging deleted stars."""
    did = record_deleted_star(
        code="TEST-001",
        name="Test Actress",
        jp="テスト",
        handle="test-actress",
        star_page_url="https://ijavtorrent.com/actress/test-actress-99999",
        profile={"style": "rose", "height_cm": 165},
        titles_count=12,
        cover_url="/images/titles/test-001/test-001_thumb.webp",
    )
    assert did > 0

    entry = get_deleted_star(did)
    assert entry is not None
    assert entry["code"] == "TEST-001"
    assert entry["name"] == "Test Actress"
    assert entry["titles_count"] == 12
    assert entry["profile"] == {"style": "rose", "height_cm": 165}
    assert entry["restored_at"] is None

    items = list_deleted_stars(query="Actress")
    assert any(it["id"] == did for it in items)

    assert mark_deleted_star_restored(did) is True
    after = get_deleted_star(did)
    assert after is not None and after["restored_at"] is not None

    unrestored = list_deleted_stars(include_restored=False)
    assert all(it["id"] != did for it in unrestored)

    assert purge_deleted_star_entry(did) is True
    assert get_deleted_star(did) is None


def test_title_comments_lifecycle(pg_test_db):
    """Adding, listing, batch-fetching, and deleting title danmaku comments."""
    pg_test_db.execute("DELETE FROM title_comments WHERE code = 'ABC-123'")
    c1 = add_comment(code="abc-123", star_code="star-1", content="Great cinematography", color="#FFFFFF")
    c2 = add_comment(code="ABC-123", star_code="STAR-1", content="Top pick!", color="#FF6B8A")
    assert c1["code"] == "ABC-123"
    assert c2["id"] > c1["id"]

    items = list_comments("abc-123")
    assert [c["id"] for c in items] == [c2["id"], c1["id"]]

    batch = list_comments_batch(["ABC-123", "NOPE-999"])
    assert len(batch["ABC-123"]) == 2
    assert "NOPE-999" not in batch

    removed = delete_comment(c1["id"])
    assert removed == {"id": c1["id"], "code": "ABC-123"}
    assert delete_comment(c1["id"]) is None
    assert len(list_comments("ABC-123")) == 1


@pytest.mark.asyncio
async def test_restore_deleted_star_builds_valid_add_star_request(pg_test_db, monkeypatch):
    """Regression: restore_deleted_star must pass star_page_url (not url) to AddStarRequest."""
    from backend.routers import stars as stars_router

    did = record_deleted_star(
        code="REST-001",
        name="Restore Test Star",
        star_page_url="https://ijavtorrent.com/actress/restore-test-12345",
        titles_count=5,
    )
    captured: list[stars_router.AddStarRequest] = []

    async def fake_add_star(req: stars_router.AddStarRequest) -> stars_router.AddStarResponse:
        captured.append(req)
        return stars_router.AddStarResponse(
            name="Restore Test Star",
            code="REST-001",
            handle="restore_test",
            star_page_url=req.star_page_url,
            titles_found=5,
        )

    monkeypatch.setattr(stars_router, "add_star", fake_add_star)
    res = await stars_router.restore_deleted_star(did)
    assert res["restored"] is True
    assert res["code"] == "REST-001"
    assert len(captured) == 1
    assert captured[0].star_page_url == "https://ijavtorrent.com/actress/restore-test-12345"

    entry = get_deleted_star(did)
    assert entry is not None and entry["restored_at"] is not None
    purge_deleted_star_entry(did)


def test_deleted_stars_deduplicates_and_merges_same_actress(pg_test_db):
    """Same actress deleted twice under different codes merges into one entry."""
    id1 = record_deleted_star(
        code="DUP-001",
        name="Merge Actress",
        star_page_url="https://ijavtorrent.com/actress/merge-actress-77777",
        titles_count=20,
        cover_url="/images/titles/dup-001/dup-001_mid.webp",
    )
    id2 = record_deleted_star(
        code="DUP-002",
        name="Merge Actress",
        star_page_url="https://ijavtorrent.com/actress/merge-actress-77777/",
        titles_count=8,
        cover_url=None,
    )
    items = list_deleted_stars(query="Merge Actress")
    assert len(items) == 1
    merged = items[0]
    assert merged["id"] == id2
    assert merged["delete_count"] == 2
    assert merged["titles_count"] == 20
    assert merged["cover_url"] == "/images/titles/dup-001/dup-001_mid.webp"

    # Purging the merged entry removes both underlying rows
    assert purge_deleted_star_entry(id2) is True
    assert get_deleted_star(id1) is None
    assert get_deleted_star(id2) is None


def test_disk_cover_url_fallback_chain(monkeypatch, tmp_path):
    """Replay covers: exported variants only, mid > thumb > plain original."""
    from backend.routers import stars as stars_router

    monkeypatch.setattr(stars_router, "IMAGES_DIR", str(tmp_path))
    d = tmp_path / "titles" / "abc-123"
    d.mkdir(parents=True)
    (d / "abc-123.jpg").write_bytes(b"orig")
    assert stars_router._disk_cover_url("ABC-123") == "/images/titles/abc-123/abc-123.jpg"
    (d / "abc-123_thumb.webp").write_bytes(b"t")
    assert stars_router._disk_cover_url("ABC-123") == "/images/titles/abc-123/abc-123_thumb.webp"
    (d / "abc-123_mid.webp").write_bytes(b"m")
    assert stars_router._disk_cover_url("ABC-123") == "/images/titles/abc-123/abc-123_mid.webp"
    assert stars_router._disk_cover_url("NOPE-999") is None


@pytest.mark.asyncio
async def test_deleted_star_works_sync_preview(monkeypatch, tmp_path):
    """Replay detail sync: paginated newest-first fetch, >=1080p best magnet
    by sync scoring, disk cover priority, invalid-host covers dropped to
    None (never a broken 400 proxy URL), is_new relative to deletion, and
    refresh bypassing the preview cache."""
    from backend.routers import stars as stars_router
    from scrapers.v2 import fetchers as fetchers_mod
    from scrapers.v2.tasks import sync_titles as sync_tasks_mod
    from scrapers.v2.schemas import MagnetCandidate, VideoItem
    import core.db.deleted_stars as deleted_mod

    monkeypatch.setattr(stars_router, "IMAGES_DIR", str(tmp_path))
    d = tmp_path / "titles" / "new-002"
    d.mkdir(parents=True)
    (d / "new-002_mid.webp").write_bytes(b"cover")

    url = "https://ijavtorrent.com/actress/sync-actress-4242"
    entry = {
        "id": 424242,
        "code": "OLD-001",
        "name": "Sync Actress",
        "jp": "",
        "handle": "",
        "star_page_url": url,
        "profile": None,
        "titles_count": 3,
        "cover_url": None,
        "deleted_at": "2026-12-01T10:00:00Z",
        "restored_at": None,
        "delete_count": 1,
        "sibling_codes": [],
    }
    monkeypatch.setattr(deleted_mod, "get_deleted_star", lambda _id: dict(entry))

    class _FakeFetcher:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(fetchers_mod, "HttpxFetcher", _FakeFetcher)

    calls: list[dict] = []

    async def fake_fetch_star_page(fetcher, star, semaphore, known_codes=None, max_pages=None):
        calls.append({
            "url": star.star_page_url,
            "max_pages": max_pages,
            "known": known_codes,
            "semaphore": semaphore,
        })
        return [
            VideoItem(
                code="NEW-002",
                title="New work",
                release_date="12/10/2026",
                cover_url="https://images.ijavtorrent.com/data/covers/x.jpg",
                magnets=[
                    MagnetCandidate(magnet="magnet:?xt=urn:btih:aaa720", resolution="720p", seed=99),
                    MagnetCandidate(magnet="magnet:?xt=urn:btih:bbb1080lo", resolution="1080p", seed=1),
                    MagnetCandidate(magnet="magnet:?xt=urn:btih:ccc1080hi", resolution="1080p", seed=50),
                ],
            ),
            VideoItem(
                code="OLD-900",
                title="Old work",
                release_date="01/02/2026",
                cover_url="https://evil.example.com/x.jpg",
                magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:dddold", resolution="1080p")],
            ),
            # Previously hidden by the collection filters (VR / multi-star):
            # replay preview lifts category restrictions and keeps only the
            # >=1080p magnet policy.
            VideoItem(
                code="VR-777",
                title="【VR】 Co-star Special",
                release_date="12/08/2026",
                star_count=2,
                cover_url="https://images.ijavtorrent.com/data/covers/y.jpg",
                magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:eee1080", resolution="1080p", seed=10)],
            ),
            VideoItem(
                code="PHOTO-550",
                title="写真集 Gravure Special",
                release_date="12/06/2026",
                cover_url="https://images.ijavtorrent.com/data/covers/z.jpg",
                magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:fff1080", resolution="1080p", seed=5)],
            ),
            VideoItem(
                code="OLD-720",
                title="Sub-1080p only",
                release_date="01/03/2026",
                magnets=[MagnetCandidate(magnet="magnet:?xt=urn:btih:ggg720", resolution="720p", seed=80)],
            ),
        ]

    monkeypatch.setattr(sync_tasks_mod, "fetch_star_page", fake_fetch_star_page)
    stars_router._DELETED_WORKS_CACHE.pop(url, None)

    res = await stars_router.get_deleted_star_works(entry["id"], refresh=False)
    assert len(calls) == 1
    assert calls[0]["url"] == url
    assert calls[0]["max_pages"] == sync_tasks_mod.IJAV_PREVIEW_MAX_PAGES == 1
    assert calls[0]["known"] is None
    # Process-wide preview fetch cap is passed through as the page semaphore.
    assert calls[0]["semaphore"] is stars_router._deleted_works_sem()
    assert res["new_count"] == 3
    assert res["total"] == 4

    by_code = {w["code"]: w for w in res["works"]}
    assert "OLD-720" not in by_code  # skipped: no >=1080p magnet
    assert by_code["VR-777"]["is_new"] is True
    assert by_code["VR-777"]["resolution"] == "1080p"
    assert by_code["PHOTO-550"]["is_new"] is True
    assert by_code["PHOTO-550"]["cover_url"].startswith("/api/search/cover?u=https%3A%2F%2Fimages.ijavtorrent.com%2F")
    new002 = by_code["NEW-002"]
    assert new002["is_new"] is True
    assert new002["magnet"] == "magnet:?xt=urn:btih:ccc1080hi"
    assert new002["resolution"] == "1080p"
    assert new002["cover_url"] == "/images/titles/new-002/new-002_mid.webp"

    old900 = by_code["OLD-900"]
    assert old900["is_new"] is False
    assert old900["cover_url"] is None  # invalid host: placeholder, not a 400 proxy

    # Cached second read does not refetch; refresh=1 (UI sync button) does.
    res2 = await stars_router.get_deleted_star_works(entry["id"], refresh=False)
    assert len(calls) == 1
    assert res2["new_count"] == 3
    res3 = await stars_router.get_deleted_star_works(entry["id"], refresh=True)
    assert len(calls) == 2
    assert res3["new_count"] == 3
    stars_router._DELETED_WORKS_CACHE.pop(url, None)
