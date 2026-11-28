import sqlite3
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ytmcp.config import QuotaConfig, load_settings
from ytmcp.errors import QuotaBudgetExceeded, QuotaExhausted
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.models import PlanItem
from ytmcp.services.quota_guard import QuotaGuard

pytestmark = pytest.mark.system


class CountingProvider:
    def __init__(self) -> None:
        self.calls: int = 0

    def call(self, endpoint: str) -> None:
        self.calls += 1


def run_workflow(
    guard: QuotaGuard,
    provider: CountingProvider,
    settings: QuotaConfig,
    plan: Sequence[PlanItem],
    request_id: str,
) -> None:
    guard.check(plan, request_id)
    for item in plan:
        for _ in range(item.count):
            provider.call(item.endpoint)
            units = getattr(settings.costs, item.endpoint)
            guard.record(item.endpoint, units, request_id)


PLAN = [
    PlanItem(endpoint="search_list", count=2),
    PlanItem(endpoint="videos_list", count=2),
    PlanItem(endpoint="channels_list", count=1),
    PlanItem(endpoint="playlists_insert", count=1),
    PlanItem(endpoint="playlist_items_insert", count=8),
]


@pytest.fixture
def system_env(
    tmp_path: Path,
) -> Iterator[
    tuple[
        QuotaGuard,
        QuotaLedger,
        FakeClock,
        CountingProvider,
        QuotaConfig,
        sqlite3.Connection,
    ]
]:
    conn = connect(tmp_path / "system_q.db")
    migrate(conn)
    clock = FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    settings = load_settings(env={"YTMCP_QUOTA__DAILY_BUDGET": "1000"}).quota
    ledger = QuotaLedger(conn, clock)
    guard = QuotaGuard(settings, ledger, clock)
    provider = CountingProvider()
    try:
        yield guard, ledger, clock, provider, settings, conn
    finally:
        conn.close()


def test_first_run(
    system_env: tuple[
        QuotaGuard,
        QuotaLedger,
        FakeClock,
        CountingProvider,
        QuotaConfig,
        sqlite3.Connection,
    ],
) -> None:
    guard, ledger, _, provider, settings, _ = system_env
    run_workflow(guard, provider, settings, PLAN, "r1")
    assert provider.calls == 14
    assert ledger.used_today() == 653


def test_rejected_before_any_call(
    system_env: tuple[
        QuotaGuard,
        QuotaLedger,
        FakeClock,
        CountingProvider,
        QuotaConfig,
        sqlite3.Connection,
    ],
) -> None:
    guard, ledger, _, provider, settings, _ = system_env
    run_workflow(guard, provider, settings, PLAN, "r1")
    assert provider.calls == 14
    assert ledger.used_today() == 653

    with pytest.raises(QuotaBudgetExceeded) as exc_info:
        run_workflow(guard, provider, settings, PLAN, "r2")
    msg = str(exc_info.value)
    assert "653" in msg
    assert "297" in msg
    assert provider.calls == 14
    assert ledger.used_today() == 653


def test_smaller_plan_passes(
    system_env: tuple[
        QuotaGuard,
        QuotaLedger,
        FakeClock,
        CountingProvider,
        QuotaConfig,
        sqlite3.Connection,
    ],
) -> None:
    guard, ledger, _, provider, settings, _ = system_env
    run_workflow(guard, provider, settings, PLAN, "r1")

    run_workflow(guard, provider, settings, [PlanItem(endpoint="search_list", count=2)], "r2")
    assert provider.calls == 16
    assert ledger.used_today() == 853


def test_exhausted_blocks(
    system_env: tuple[
        QuotaGuard,
        QuotaLedger,
        FakeClock,
        CountingProvider,
        QuotaConfig,
        sqlite3.Connection,
    ],
) -> None:
    guard, _, _, provider, settings, _ = system_env
    run_workflow(guard, provider, settings, PLAN, "r1")
    run_workflow(guard, provider, settings, [PlanItem(endpoint="search_list", count=2)], "r2")
    assert provider.calls == 16

    guard.mark_exhausted()
    with pytest.raises(QuotaExhausted):
        run_workflow(guard, provider, settings, [PlanItem(endpoint="videos_list", count=1)], "r3")
    assert provider.calls == 16


def test_next_day(
    system_env: tuple[
        QuotaGuard,
        QuotaLedger,
        FakeClock,
        CountingProvider,
        QuotaConfig,
        sqlite3.Connection,
    ],
) -> None:
    guard, ledger, clock, provider, settings, _ = system_env
    run_workflow(guard, provider, settings, PLAN, "r1")
    run_workflow(guard, provider, settings, [PlanItem(endpoint="search_list", count=2)], "r2")
    guard.mark_exhausted()
    with pytest.raises(QuotaExhausted):
        run_workflow(guard, provider, settings, [PlanItem(endpoint="videos_list", count=1)], "r3")
    assert provider.calls == 16

    clock.set(datetime(2026, 1, 16, 8, 0, tzinfo=UTC))
    run_workflow(guard, provider, settings, PLAN, "r4")
    assert provider.calls == 30
    assert ledger.used_today() == 653
