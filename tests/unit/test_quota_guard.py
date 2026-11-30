import sqlite3
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ytmcp.config import load_settings
from ytmcp.errors import ErrorCode, QuotaBudgetExceeded, QuotaExhausted
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.models import Endpoint, Estimate, PlanItem
from ytmcp.services.quota_guard import QuotaGuard

pytestmark = pytest.mark.unit


def P(endpoint: Endpoint, count: int) -> PlanItem:
    return PlanItem(endpoint=endpoint, count=count)


@pytest.fixture
def make(
    tmp_path: Path,
) -> Iterator[Callable[..., tuple[QuotaGuard, QuotaLedger, FakeClock, sqlite3.Connection]]]:
    conns: list[sqlite3.Connection] = []

    def _make(
        env: dict[str, str] | None = None,
        start: datetime | None = None,
    ) -> tuple[QuotaGuard, QuotaLedger, FakeClock, sqlite3.Connection]:
        db_path = tmp_path / "g.db"
        conn = connect(db_path)
        conns.append(conn)
        migrate(conn)
        dt = start if start is not None else datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
        clock = FakeClock(dt)
        settings = load_settings(env=env or {}).quota
        ledger = QuotaLedger(conn, clock)
        guard = QuotaGuard(settings, ledger, clock)
        return guard, ledger, clock, conn

    try:
        yield _make
    finally:
        for c in conns:
            c.close()


def test_defaults_status(make: Any) -> None:
    guard, _, _, _ = make()
    status = guard.status()
    assert status.used_today == 0
    assert status.remaining == 9500
    assert status.reserve == 500
    assert status.machine_remaining == 2000
    assert status.reset_at == datetime(2026, 1, 16, 8, 0, tzinfo=UTC)
    assert status.exhausted is False


def test_estimate_values(make: Any) -> None:
    guard, _, _, _ = make()
    plan = [
        P("search_list", 2),
        P("videos_list", 2),
        P("channels_list", 1),
        P("playlists_insert", 1),
        P("playlist_items_insert", 8),
    ]
    assert guard.estimate(plan) == 653
    assert guard.estimate([]) == 0
    assert guard.estimate([P("search_list", 0)]) == 0

    guard2, _, _, _ = make(env={"YTMCP_QUOTA__COSTS__SEARCH_LIST": "10"})
    assert guard2.estimate([P("search_list", 2)]) == 20


def test_machine_budget_dominates(make: Any) -> None:
    guard, _, _, _ = make()
    est = guard.check([P("playlists_insert", 40)], "r1")
    assert est == Estimate(units=2000, remaining_after=0)

    with pytest.raises(QuotaBudgetExceeded) as exc_info:
        guard.check([P("playlists_insert", 40), P("videos_list", 1)], "r2")
    msg = str(exc_info.value)
    assert "2001" in msg
    assert "2000" in msg


def test_global_budget_dominates(make: Any) -> None:
    guard, _, _, _ = make(
        env={
            "YTMCP_QUOTA__DAILY_BUDGET": "1000",
            "YTMCP_QUOTA__SAFETY_RESERVE_PCT": "10",
            "YTMCP_QUOTA__MACHINE_DAILY_BUDGET": "20000",
        }
    )
    status = guard.status()
    assert status.reserve == 100
    assert status.remaining == 900

    est = guard.check([P("search_list", 9)], "r1")
    assert est.units == 900
    assert est.remaining_after == 0

    with pytest.raises(QuotaBudgetExceeded) as exc_info:
        guard.check([P("search_list", 9), P("videos_list", 1)], "r2")
    msg = str(exc_info.value)
    assert "901" in msg
    assert "900" in msg


def test_five_percent_reserve(make: Any) -> None:
    guard, _, _, _ = make(env={"YTMCP_QUOTA__MACHINE_DAILY_BUDGET": "20000"})
    est = guard.check([P("search_list", 95)], "r1")
    assert est.units == 9500
    assert est.remaining_after == 0

    with pytest.raises(QuotaBudgetExceeded):
        guard.check([P("search_list", 95), P("videos_list", 1)], "r2")


def test_used_reduces_limit(make: Any) -> None:
    guard, _, _, _ = make()
    guard.record("playlists_insert", 1500, "r0")
    status = guard.status()
    assert status.used_today == 1500
    assert status.remaining == 8000
    assert status.machine_remaining == 500

    est = guard.check([P("playlists_insert", 10)], "r1")
    assert est.units == 500
    assert est.remaining_after == 0

    with pytest.raises(QuotaBudgetExceeded):
        guard.check([P("playlists_insert", 10), P("videos_list", 1)], "r2")


def test_persistence(make: Any, tmp_path: Path) -> None:
    guard, _, clock, conn = make()
    guard.record("playlists_insert", 100, "r0")
    assert guard.status().used_today == 100

    settings = load_settings(env={}).quota
    ledger_same = QuotaLedger(conn, clock)
    guard_same = QuotaGuard(settings, ledger_same, clock)
    assert guard_same.status().used_today == 100

    conn2 = connect(tmp_path / "g.db")
    try:
        ledger2 = QuotaLedger(conn2, clock)
        guard2 = QuotaGuard(settings, ledger2, clock)
        assert guard2.status().used_today == 100
    finally:
        conn2.close()


def test_day_reset(make: Any) -> None:
    guard, _, clock, _ = make()
    guard.record("playlists_insert", 1500, "r0")
    assert guard.status().used_today == 1500

    clock.set(datetime(2026, 1, 16, 7, 59, 59, tzinfo=UTC))
    assert guard.status().used_today == 1500

    clock.set(datetime(2026, 1, 16, 8, 0, 0, tzinfo=UTC))
    assert guard.status().used_today == 0
    assert guard.status().machine_remaining == 2000
    est = guard.check([P("playlists_insert", 40)], "r1")
    assert est.units == 2000
    assert est.remaining_after == 0


def test_exhausted(make: Any) -> None:
    guard, _, clock, _ = make()
    guard.mark_exhausted()
    status = guard.status()
    assert status.exhausted is True

    with pytest.raises(QuotaExhausted) as exc_info:
        guard.check([P("videos_list", 1)], "r1")
    exc = exc_info.value
    assert exc.code == ErrorCode.QUOTA_EXHAUSTED
    assert "2026-01-16T08:00:00+00:00" in str(exc)

    est_empty = guard.check([], "r_empty")
    assert est_empty.units == 0

    clock.set(datetime(2026, 1, 16, 8, 0, 0, tzinfo=UTC))
    assert guard.status().exhausted is False
    est_new = guard.check([P("videos_list", 1)], "r2")
    assert est_new.units == 1


def test_check_does_not_write(make: Any) -> None:
    guard, _, _, conn = make()
    guard.check([P("videos_list", 1)], "r1")
    guard.check([], "r2")
    with pytest.raises(QuotaBudgetExceeded):
        guard.check([P("playlists_insert", 50)], "r3")

    cur = conn.execute("SELECT COUNT(*) FROM quota_ledger")
    row = cur.fetchone()
    assert row[0] == 0


def test_record_and_spent(make: Any) -> None:
    guard, ledger, _, _ = make()
    guard.record("videos_list", 1, "r1")
    guard.record("videos_list", 1, "r1")

    assert ledger.spent_for("r1") == 2
    assert guard.status().used_today == 2

    with pytest.raises(ValueError):
        guard.record("nope", 1, "r1")


def test_overspent(make: Any) -> None:
    guard, _, _, _ = make()
    guard.record("playlists_insert", 2500, "r0")
    status = guard.status()
    assert status.remaining == 7000
    assert status.machine_remaining == -500

    est = guard.check([], "r")
    assert est == Estimate(units=0, remaining_after=-500)

    with pytest.raises(QuotaBudgetExceeded) as exc_info:
        guard.check([P("videos_list", 1)], "r")
    assert "remaining budget of 0 units" in str(exc_info.value)


def test_log_request(make: Any) -> None:
    guard, _, _, conn = make()
    guard.record("search_list", 100, "r1")
    guard.log_request("r1", "find_similar_videos", 102, "ok")

    cur = conn.execute(
        "SELECT est_units, actual_units, outcome FROM request_log WHERE request_id = ?",
        ("r1",),
    )
    row = cur.fetchone()
    assert row is not None
    assert row[0] == 102
    assert row[1] == 100
    assert row[2] == "ok"

    guard.log_request("r2", "find_similar_videos", None, "ok")
    cur2 = conn.execute(
        "SELECT est_units, actual_units, outcome FROM request_log WHERE request_id = ?",
        ("r2",),
    )
    row2 = cur2.fetchone()
    assert row2 is not None
    assert row2[0] is None
    assert row2[1] == 0
    assert row2[2] == "ok"


def test_plan_validation(make: Any) -> None:
    guard, _, _, _ = make()
    with pytest.raises(TypeError):
        guard.check([{"endpoint": "videos_list", "count": 1}], "r")  # type: ignore[list-item]

    with pytest.raises(TypeError):
        guard.estimate([{"endpoint": "videos_list", "count": 1}])  # type: ignore[list-item]

    with pytest.raises(ValueError):
        guard.check([], "")

    with pytest.raises(ValueError):
        guard.check([], None)  # type: ignore[arg-type]


def test_error_attributes(make: Any) -> None:
    guard, _, _, _ = make()
    with pytest.raises(QuotaBudgetExceeded) as exc_info:
        guard.check([P("playlists_insert", 50)], "r1")
    exc_budget = exc_info.value
    assert exc_budget.retryable is True
    assert exc_budget.code == ErrorCode.QUOTA_BUDGET_EXCEEDED

    guard.mark_exhausted()
    with pytest.raises(QuotaExhausted) as exc_info_ex:
        guard.check([P("videos_list", 1)], "r2")
    exc_exhausted = exc_info_ex.value
    assert exc_exhausted.retryable is True
    assert exc_exhausted.code == ErrorCode.QUOTA_EXHAUSTED


def test_estimate_is_fast(make: Any) -> None:
    guard, _, _, _ = make()
    plan = [P("videos_list", 1)] * 20
    for _ in range(10):
        guard.estimate(plan)

    start = time.perf_counter()
    res = guard.estimate(plan)
    elapsed = time.perf_counter() - start

    assert res == 20
    assert elapsed < 0.005


def test_reserve_is_rounded_down_to_whole_units(make: Any) -> None:
    # H2: 999 x 5 % = 49.95; the reserve is a whole number of units, rounded down.
    guard, _, _, _ = make(env={"YTMCP_QUOTA__DAILY_BUDGET": "999"})
    status = guard.status()
    assert status.reserve == 49
    assert status.remaining == 999 - 49
