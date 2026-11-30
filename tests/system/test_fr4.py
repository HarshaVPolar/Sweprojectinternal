"""System tests for analyse_engagement (B29, FR-4.1 to FR-4.7) on the synthetic fixtures."""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from similar_helpers import FIXTURES, CountingProvider, SpyGuard
from ytmcp.config import load_settings
from ytmcp.errors import AuthRequired
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.services.engagement_service import LIMITATIONS, EngagementService
from ytmcp.services.quota_guard import QuotaGuard

pytestmark = pytest.mark.system

NOW = datetime(2026, 7, 15, 12, 0, tzinfo=UTC)  # the synthetic data ends on 2026-06-30
ALL_DIMS = ["channels", "categories", "trend", "duration"]
LIMITS_TEXT = (
    "Data limits: YouTube does not provide watch history, and liked videos have no like "
    "timestamps, so trends for likes use the video publication date."
)
WRITES = {"create_playlist", "add_playlist_item"}


class Env:
    def __init__(self, tmp_path: Path, now: datetime = NOW, provider: Any = None) -> None:
        self.conn = connect(tmp_path / "e.db")
        migrate(self.conn)
        clock = FakeClock(now)
        settings = load_settings(env={})
        self.provider = CountingProvider(provider or FixtureYouTubeProvider(FIXTURES))
        self.guard = SpyGuard(QuotaGuard(settings.quota, QuotaLedger(self.conn, clock), clock))
        self.service = EngagementService(
            self.provider,  # type: ignore[arg-type]
            self.guard,  # type: ignore[arg-type]
            Cache(self.conn, clock, settings.cache),
            clock,
            settings,
        )

    def analyse(
        self, period: str = "last_90d", compare_to: str = "previous_period", **kw: Any
    ) -> Any:
        return self.service.analyse(
            period,
            compare_to,
            kw.get("dimensions", ALL_DIMS),
            kw.get("top_k", 10),
            kw.get("granularity", "month"),
        )


@pytest.fixture
def env(tmp_path: Path) -> Any:
    e = Env(tmp_path)
    yield e
    e.conn.close()


def test_limitations_text_is_the_contract_text() -> None:
    assert LIMITATIONS == LIMITS_TEXT


def test_every_dimension_is_present(env: Env) -> None:
    r = env.analyse("last_365d")
    assert set(r.statistics) == set(ALL_DIMS)
    assert r.statistics["channels"] and len(r.statistics["channels"]) <= 10
    assert r.statistics["categories"]
    assert r.statistics["trend"]
    assert r.statistics["duration"]["count"] > 0
    assert sum(r.statistics["duration"]["buckets"].values()) == r.statistics["duration"]["count"]


def test_limitations_and_timestamp_used_always_present(env: Env) -> None:
    for period in ("last_30d", "last_90d", "last_365d", "all"):
        r = env.analyse(period)
        assert r.limitations == LIMITS_TEXT
        assert set(r.timestamp_used) == {"likes", "playlists", "subscriptions"}
        assert "publication" in r.timestamp_used["likes"]
        assert "added" in r.timestamp_used["playlists"]
        assert "subscri" in r.timestamp_used["subscriptions"]


def test_only_requested_dimensions(env: Env) -> None:
    r = env.analyse(dimensions=["duration"])
    assert set(r.statistics) == {"duration"}


def test_previous_period_comparison(env: Env) -> None:
    r = env.analyse("last_90d")
    assert r.comparison is not None
    for metric in r.comparison.values():
        assert set(metric) == {"current", "previous", "abs_change", "rel_change"}
        assert metric["abs_change"] == metric["current"] - metric["previous"]
    assert env.analyse("last_90d", "none").comparison is None


def test_period_all_has_no_comparison_and_a_notice(env: Env) -> None:
    r = env.analyse("all")
    assert r.comparison is None
    assert r.notices


def test_period_cuts_the_data(env: Env) -> None:
    short = env.analyse("last_30d", dimensions=["duration"]).statistics["duration"]["count"]
    long = env.analyse("last_365d", dimensions=["duration"]).statistics["duration"]["count"]
    every = env.analyse("all", dimensions=["duration"]).statistics["duration"]["count"]
    assert short <= long <= every
    assert long < every  # the fixtures reach back to early 2025


def test_empty_period_returns_zeros_not_an_error(tmp_path: Path) -> None:
    e = Env(tmp_path, now=datetime(2040, 1, 1, tzinfo=UTC))
    r = e.analyse("last_30d")
    assert r.statistics["duration"]["count"] == 0
    assert r.statistics["channels"] == []
    assert r.statistics["categories"] == []
    assert "No activity in this period." in r.notices
    assert r.limitations == LIMITS_TEXT
    e.conn.close()


def test_no_write_calls_and_small_plan(env: Env) -> None:
    env.analyse("all")
    assert not WRITES & set(env.provider.calls)
    assert env.guard.units and 10 <= max(env.guard.units) <= 30


def test_no_authorisation_raises_auth_required(tmp_path: Path) -> None:
    class NoAuth:
        def __getattr__(self, name: str) -> Any:
            def refuse(*args: Any, **kwargs: Any) -> Any:
                raise AuthRequired()

            return refuse

    e = Env(tmp_path, provider=NoAuth())
    with pytest.raises(AuthRequired):
        e.analyse()
    e.conn.close()


# --- through the MCP interface ----------------------------------------------------------


def test_tool_returns_report(tmp_path: Path) -> None:
    async def scenario() -> dict[str, Any]:
        env = {**os.environ, "YTMCP_PROVIDER": "fixture", "YTMCP_DATA_DIR": str(tmp_path)}
        params = StdioServerParameters(command=sys.executable, args=["-m", "ytmcp"], env=env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            result = await session.call_tool("analyse_engagement", {"period": "all"})
            return cast(dict[str, Any], json.loads(result.content[1].text))  # type: ignore[union-attr]

    payload = asyncio.run(asyncio.wait_for(scenario(), timeout=90))
    assert payload["ok"] is True, payload
    data = payload["data"]
    assert {"statistics", "comparison", "timestamp_used", "limitations", "narrative"} <= set(data)
    assert data["limitations"] == LIMITS_TEXT
    assert data["comparison"] is None
    for ch in data["statistics"]["channels"]:
        assert ch["title"].startswith("[[UNTRUSTED_YOUTUBE_TEXT]]")
