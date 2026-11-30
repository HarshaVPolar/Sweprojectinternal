import pathlib
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import EXHAUSTED_ENDPOINT, QuotaLedger

pytestmark = pytest.mark.unit


@pytest.fixture
def ledger_env(
    tmp_path: pathlib.Path,
) -> Iterator[tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path]]:
    db_path = tmp_path / "q.db"
    conn = connect(db_path)
    migrate(conn)
    clock = FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    ledger = QuotaLedger(conn, clock)
    try:
        yield ledger, clock, conn, db_path
    finally:
        conn.close()


def rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM quota_ledger ORDER BY entry_id ASC")
    return cursor.fetchall()


def test_totals(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, _, _ = ledger_env
    ledger.record("r1", "search_list", 100)
    ledger.record("r1", "videos_list", 1)
    ledger.record("r2", "videos_list", 1)

    assert ledger.used_today() == 102
    assert ledger.spent_for("r1") == 101
    assert ledger.spent_for("r2") == 1
    assert ledger.spent_for("missing") == 0


def test_row_content(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, conn, _ = ledger_env
    ledger.record("r1", "search_list", 100)

    all_rows = rows(conn)
    assert len(all_rows) == 1
    row = all_rows[0]
    assert row["request_id"] == "r1"
    assert row["endpoint"] == "search_list"
    assert row["units"] == 100
    assert row["pt_day"] == "2026-01-15"
    assert row["created_at"] == "2026-01-15T12:00:00+00:00"


def test_day_rollover(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, clock, conn, _ = ledger_env
    ledger.record("r1", "search_list", 100)

    clock.set(datetime(2026, 1, 16, 7, 59, 59, tzinfo=UTC))
    assert ledger.used_today() == 100

    clock.set(datetime(2026, 1, 16, 8, 0, 0, tzinfo=UTC))
    assert ledger.used_today() == 0

    ledger.record("r1", "videos_list", 7)
    assert ledger.used_today() == 7

    all_rows = rows(conn)
    assert len(all_rows) == 2
    assert all_rows[0]["pt_day"] == "2026-01-15"
    assert all_rows[1]["pt_day"] == "2026-01-16"

    clock.set(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    assert ledger.used_today() == 100
    assert ledger.spent_for("r1") == 107


def test_dst_boundary(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, clock, conn, _ = ledger_env
    clock.set(datetime(2026, 7, 1, 6, 59, 59, tzinfo=UTC))
    ledger.record("r1", "videos_list", 5)

    all_rows = rows(conn)
    assert len(all_rows) == 1
    assert all_rows[0]["pt_day"] == "2026-06-30"

    clock.set(datetime(2026, 7, 1, 7, 0, 0, tzinfo=UTC))
    assert ledger.used_today() == 0


def test_custom_zone(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    _, _, conn, _ = ledger_env
    clock_kolkata = FakeClock(
        datetime(2026, 1, 15, 18, 29, 59, tzinfo=UTC),
        reset_tz="Asia/Kolkata",
    )
    ledger_kolkata = QuotaLedger(conn, clock_kolkata)

    ledger_kolkata.record("r1", "videos_list", 10)
    all_rows = rows(conn)
    assert len(all_rows) == 1
    assert all_rows[0]["pt_day"] == "2026-01-15"

    clock_kolkata.set(datetime(2026, 1, 15, 18, 30, 0, tzinfo=UTC))
    assert ledger_kolkata.used_today() == 0

    ledger_kolkata.record("r2", "videos_list", 5)
    all_rows2 = rows(conn)
    assert len(all_rows2) == 2
    assert all_rows2[1]["pt_day"] == "2026-01-16"


def test_persistence(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, clock, conn, db_path = ledger_env
    ledger.record("r1", "search_list", 100)

    # New QuotaLedger on same connection
    ledger_same = QuotaLedger(conn, clock)
    assert ledger_same.used_today() == 100

    # Second connection to the same DB file
    conn2 = connect(db_path)
    try:
        ledger2 = QuotaLedger(conn2, clock)
        assert ledger2.used_today() == 100
    finally:
        conn2.close()


def test_exhausted_lifecycle(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, clock, conn, _ = ledger_env
    assert ledger.is_exhausted() is False

    ledger.mark_exhausted()
    assert ledger.is_exhausted() is True

    all_rows = rows(conn)
    assert len(all_rows) == 1
    assert all_rows[0]["endpoint"] == "__exhausted__"
    assert all_rows[0]["request_id"] == "__exhausted__"
    assert all_rows[0]["units"] == 0
    assert all_rows[0]["pt_day"] == "2026-01-15"

    # Second mark_exhausted() on same day adds no row
    ledger.mark_exhausted()
    assert len(rows(conn)) == 1
    assert ledger.used_today() == 0

    # Next day
    clock.set(datetime(2026, 1, 16, 8, 0, tzinfo=UTC))
    assert ledger.is_exhausted() is False

    ledger.mark_exhausted()
    assert len(rows(conn)) == 2
    assert ledger.is_exhausted() is True

    # Returning to previous day recognizes that day's existing marker
    clock.set(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    assert ledger.is_exhausted() is True


def test_exhausted_not_counted(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, _, _ = ledger_env
    ledger.record("r", "videos_list", 5)
    ledger.mark_exhausted()

    assert ledger.used_today() == 5
    assert ledger.spent_for("__exhausted__") == 0


@pytest.mark.parametrize(
    ("request_id", "endpoint", "units"),
    [
        ("r1", "nope", 1),
        ("r1", "__exhausted__", 1),
        ("r1", "search", 1),
        ("r1", 5, 1),
        ("r1", None, 1),
        ("r1", "videos_list", -1),
        ("r1", "videos_list", True),
        ("r1", "videos_list", 1.5),
        ("r1", "videos_list", "5"),
        ("r1", "videos_list", None),
        ("", "videos_list", 1),
        (None, "videos_list", 1),
        (5, "videos_list", 1),
        ("__exhausted__", "videos_list", 1),
    ],
)
def test_invalid_record(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
    request_id: Any,
    endpoint: Any,
    units: Any,
) -> None:
    ledger, _, conn, _ = ledger_env
    with pytest.raises(ValueError):
        ledger.record(request_id, endpoint, units)

    assert len(rows(conn)) == 0


def test_zero_units(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, conn, _ = ledger_env
    ledger.record("r", "videos_list", 0)

    all_rows = rows(conn)
    assert len(all_rows) == 1
    assert all_rows[0]["units"] == 0
    assert ledger.used_today() == 0


def test_log_request(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, conn, _ = ledger_env
    ledger.log_request("r1", "find_similar_videos", 102, 100, "ok")

    cursor = conn.cursor()
    cursor.execute("SELECT * FROM request_log")
    req_rows = cursor.fetchall()
    assert len(req_rows) == 1
    assert req_rows[0]["request_id"] == "r1"
    assert req_rows[0]["tool_name"] == "find_similar_videos"
    assert req_rows[0]["est_units"] == 102
    assert req_rows[0]["actual_units"] == 100
    assert req_rows[0]["outcome"] == "ok"
    assert req_rows[0]["created_at"] == "2026-01-15T12:00:00+00:00"

    # Second call replaces existing row
    ledger.log_request("r1", "find_similar_videos", None, 7, "QUOTA_BUDGET_EXCEEDED")
    cursor.execute("SELECT * FROM request_log")
    req_rows2 = cursor.fetchall()
    assert len(req_rows2) == 1
    assert req_rows2[0]["est_units"] is None
    assert req_rows2[0]["actual_units"] == 7
    assert req_rows2[0]["outcome"] == "QUOTA_BUDGET_EXCEEDED"

    ledger.log_request("r2", "find_similar_videos", 10, 10, "a.b-c_1")
    cursor.execute("SELECT * FROM request_log WHERE request_id = 'r2'")
    assert cursor.fetchone()["outcome"] == "a.b-c_1"


def test_invalid_log_request(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, conn, _ = ledger_env

    # Invalid request IDs
    for invalid_rid in ["", None]:
        with pytest.raises(ValueError):
            ledger.log_request(invalid_rid, "find_similar_videos", 10, 10, "ok")  # type: ignore[arg-type]

    # Invalid tool names
    for invalid_tname in ["", None, 5]:
        with pytest.raises(ValueError):
            ledger.log_request("r1", invalid_tname, 10, 10, "ok")  # type: ignore[arg-type]

    # Invalid est_units
    for invalid_est in [-1, True, 1.5, "5"]:
        with pytest.raises(ValueError):
            ledger.log_request("r1", "find_similar_videos", invalid_est, 10, "ok")  # type: ignore[arg-type]

    # Invalid actual_units
    for invalid_act in [None, -1, True]:
        with pytest.raises(ValueError):
            ledger.log_request("r1", "find_similar_videos", 10, invalid_act, "ok")  # type: ignore[arg-type]

    # Invalid outcomes
    for invalid_out in ["", "bad outcome!", "a" * 65, None, 5]:
        with pytest.raises(ValueError):
            ledger.log_request("r1", "find_similar_videos", 10, 10, invalid_out)  # type: ignore[arg-type]

    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM request_log")
    assert cursor.fetchone()[0] == 0


def test_request_log_not_counted(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, _, _ = ledger_env
    ledger.log_request("r1", "find_similar_videos", 100, 100, "ok")
    assert ledger.used_today() == 0


def test_constant() -> None:
    assert EXHAUSTED_ENDPOINT == "__exhausted__"


# --- H2 mutation testing ---------------------------------------------------------------


def test_spent_for_a_non_string_id_is_zero(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, _, _, _ = ledger_env
    ledger.record("r1", "search_list", 100)
    assert ledger.spent_for(None) == 0  # type: ignore[arg-type]
    assert ledger.spent_for(1) == 0  # type: ignore[arg-type]


def test_exhausted_marker_records_when_it_was_set(
    ledger_env: tuple[QuotaLedger, FakeClock, sqlite3.Connection, pathlib.Path],
) -> None:
    ledger, clock, conn, _ = ledger_env
    ledger.mark_exhausted()
    assert rows(conn)[0]["created_at"] == clock.now().isoformat()
