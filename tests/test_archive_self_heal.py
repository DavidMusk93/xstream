from __future__ import annotations

import pytest

from core.db.archive_state import _parse_size_gb, load_archive_states, swap_stalled_liked_magnet, upsert_archive_state


def test_parse_size_gb_handles_units() -> None:
    assert _parse_size_gb("5.4gb") == pytest.approx(5.4)
    assert _parse_size_gb("512mb") == pytest.approx(0.5)
    assert _parse_size_gb("1tb") == pytest.approx(1024.0)
    assert _parse_size_gb(None) == 0.0


def test_archive_state_persist_and_hd_only_swap(pg_test_db) -> None:
    from psycopg.types.json import Jsonb
    from core.db.connection import _conn

    h_dead = "1111" * 10
    h_sd = "2222" * 10
    h_hd = "3333" * 10

    upsert_archive_state(
        h_dead,
        "failed",
        last_node="cc",
        last_job_id="cc-1",
        last_error="bt_archive stalled for 300s at 0/5000000000",
        retry_count=2,
        next_retry_at=123456.0,
    )
    states = load_archive_states()
    assert h_dead in states
    assert states[h_dead]["status"] == "failed"
    assert states[h_dead]["retry_count"] == 2
    assert states[h_dead]["next_retry_at"] == 123456.0

    # Insert a liked title with one SD alt (1.4gb) and one FHD alt (5.5gb)
    conn = _conn()
    try:
        star_id = conn.execute(
            "INSERT INTO stars (code, name) VALUES (%s, %s) RETURNING id",
            ("teststar", "Test Star"),
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO titles (star_id, code, title, magnet, magnet_hash, resolution, user_liked, all_magnets)
            VALUES (%s, %s, %s, %s, %s, %s, 1, %s)
            """,
            (
                star_id,
                "TEST-001",
                "Test HD swap",
                f"magnet:?xt=urn:btih:{h_dead}",
                h_dead,
                "[FHD]",
                Jsonb([
                    {"magnet": f"magnet:?xt=urn:btih:{h_dead}", "resolution": "[FHD]", "size": "5.4gb"},
                    {"magnet": f"magnet:?xt=urn:btih:{h_sd}", "resolution": "[HD/720p]", "size": "1.4gb"},
                    {"magnet": f"magnet:?xt=urn:btih:{h_hd}", "resolution": "[FHD]", "size": "5.5gb"},
                ]),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    swapped = swap_stalled_liked_magnet(h_dead)
    assert swapped is not None
    code, new_h, _ = swapped
    assert code == "TEST-001"
    # Must skip the 1.4gb SD/720p entry and pick the 5.5gb HD alternate
    assert new_h == h_hd
