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
