from __future__ import annotations

from typing import Any

import pytest

from backend.services import bt_client


class _Resp:
    def __init__(self, code: int, data: dict[str, Any]) -> None:
        self.status_code = code
        self._data = data

    def json(self) -> dict[str, Any]:
        return self._data


class _Client:
    async def get(self, url: str, **_kwargs: Any) -> _Resp:
        if url.endswith("/api/cluster/nodes"):
            return _Resp(
                200,
                {
                    "nodes": [
                        {
                            "id": "cc",
                            "is_local": True,
                            "healthy": True,
                            "disk_total_bytes": 200 * 1024**3,
                            "disk_available_bytes": 90 * 1024**3,
                        },
                        {
                            "id": "gdrive",
                            "node_type": "gdrive",
                            "healthy": True,
                            "disk_total_bytes": 5 * 1024**4,
                            "disk_available_bytes": 4 * 1024**4,
                        },
                    ]
                },
            )
        return _Resp(404, {})


@pytest.mark.asyncio
async def test_get_cache_tiers_aggregates_l1_l2_l3(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XSTREAM_BT_URL", "http://127.0.0.1:8766")
    monkeypatch.setattr(bt_client, "_tiers_cache", None)
    monkeypatch.setattr(bt_client, "_l3_confirmed", {"aaaa" * 10, "bbbb" * 10})
    monkeypatch.setattr(bt_client, "_get_client", lambda: _Client())

    async def _fake_metrics() -> dict[str, Any]:
        return {"used_bytes": 10 * 1024**3, "max_bytes": 40 * 1024**3, "total": 2}

    async def _fake_list() -> dict[str, Any]:
        return {
            "items": [
                {"hash": "cccc" * 10, "local_size": 1024, "state": "downloading"},
                {"hash": "dddd" * 10, "local_size": 0, "state": "paused"},
            ]
        }

    monkeypatch.setattr(bt_client, "cache_metrics", _fake_metrics)
    monkeypatch.setattr(bt_client, "cache_list", _fake_list)

    out = await bt_client.get_cache_tiers(force=True)
    assert out["l1"]["active"] == 1
    assert out["l1"]["hashes"] == ["cccc" * 10]
    assert out["l2"]["available_bytes"] == 90 * 1024**3
    assert out["l3"]["healthy"] is True
    assert out["l3"]["archived_count"] == 2
    assert out["l3"]["used_bytes"] == 1 * 1024**4
    assert out["l3"]["available_bytes"] == 4 * 1024**4
