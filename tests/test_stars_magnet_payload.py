"""tests/test_stars_magnet_payload.py — /api/stars ships info-hashes, not magnets

The home payload is the biggest object the frontend fetches on every load, and
full magnet URIs (dn + 5 trackers, ~780B each) made it grow with the library
(~1.4MB of a 2.5MB body at ~1.9k titles). The shelf only ever needs the 40-hex
info-hash (play opens the player by hash, cache badges are hash lookups), so:

  * ``Title.btih`` carries the hash;
  * ``Title.magnet`` is gone from the list payload;
  * ``GET /api/stars/titles/{code}/magnet`` serves the full URI for the
    copy-magnet action.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

HASH = "a1" * 20
MAGNET = f"magnet:?xt=urn:btih:{HASH}&dn=TEST-001%20example&tr=udp%3A%2F%2Ftracker.test%3A80"


@pytest.fixture()
def stars_db(pg_test_db, tmp_path, monkeypatch):
    from backend.routers import stars

    cfg = {"stars": [{"name": "Alpha", "code": "AAA-001"}]}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(stars, "CONFIG_PATH", str(path))
    monkeypatch.setattr(stars, "IMAGES_DIR", str(tmp_path / "images"))

    pg_test_db.execute("INSERT INTO stars (id, code, name) VALUES (1, 'AAA-001', 'Alpha')")
    pg_test_db.execute(
        """
        INSERT INTO titles (star_id, star_code, code, title, magnet, magnet_hash, magnet_status)
        VALUES (1, 'AAA-001', 'TEST-001', 'a title', %s, %s, 'ok')
        """,
        (MAGNET, HASH),
    )
    stars.invalidate_stars_cache()
    return pg_test_db


def test_payload_carries_btih_not_full_magnet(stars_db):
    from backend.routers.stars import _build_stars_response

    payload = _build_stars_response()
    title = payload[0]["titles"][0]
    assert title["btih"] == HASH
    assert "magnet" not in title, "full magnet URIs must stay out of the list payload"
    assert title["magnet_status"] == "ok"


def test_btih_falls_back_to_the_magnet_uri(stars_db):
    """Rows without magnet_hash still expose the hash parsed from the URI."""
    from backend.routers.stars import _build_stars_response

    stars_db.execute("UPDATE titles SET magnet_hash = NULL WHERE code = 'TEST-001'")
    payload = _build_stars_response()
    assert payload[0]["titles"][0]["btih"] == HASH


def test_magnet_endpoint_returns_full_uri(stars_db):
    from backend.routers.auth import require_auth
    from backend.routers import stars

    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: None
    app.include_router(stars.router)
    client = TestClient(app)

    res = client.get("/api/stars/titles/TEST-001/magnet")
    assert res.status_code == 200
    assert res.json() == {"code": "TEST-001", "magnet": MAGNET}

    assert client.get("/api/stars/titles/NOPE-999/magnet").status_code == 404
