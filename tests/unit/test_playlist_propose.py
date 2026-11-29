"""Unit tests for PlaylistService.propose (B24, FR-5.1 to FR-5.8, FR-5.12)."""

import re
import sqlite3
import uuid
from collections.abc import Callable, Generator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ytmcp.config import Settings, load_settings
from ytmcp.errors import ChannelRequired, QuotaBudgetExceeded
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.models import PlanItem, PlaylistRequest, ProposalState
from ytmcp.providers.api_provider import CHANNEL_PARTS
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.services.confirmation_gate import items_hash, load_proposal
from ytmcp.services.playlist_service import PlaylistService
from ytmcp.services.quota_guard import QuotaGuard

pytestmark = pytest.mark.unit

TOPIC = "linear algebra"
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
CHANNELS = ["UC" + c * 22 for c in "ABCDE"]
MY_CHANNEL = "UC" + "M" * 22


def video(
    vid: str,
    title: str,
    *,
    duration: str | None = "PT10M",
    channel: str = CHANNELS[0],
    language: str | None = "en",
    privacy: str = "public",
    live: str = "none",
    embeddable: bool = True,
) -> dict[str, Any]:
    snippet: dict[str, Any] = {
        "publishedAt": "2024-05-01T10:00:00Z",
        "channelId": channel,
        "channelTitle": f"Channel {channel[2]}",
        "title": title,
        "description": "Vectors, matrices and linear maps.",
        "tags": ["linear algebra", "matrices"],
        "categoryId": "27",
        "liveBroadcastContent": live,
    }
    if language is not None:
        snippet["defaultAudioLanguage"] = language
    item: dict[str, Any] = {
        "id": vid,
        "snippet": snippet,
        "contentDetails": {} if duration is None else {"duration": duration},
        "status": {"privacyStatus": privacy, "embeddable": embeddable},
    }
    return item


# 12 good videos at 10 minutes over 5 channels (cap 3) reach exactly 2 hours.
GOOD = [
    video(f"good{i:07d}", f"Linear algebra lecture {i}", channel=CHANNELS[i % 5])
    for i in range(1, 13)
]
UNKNOWN_LANG = video(
    "unknownlang", "Linear algebra linear algebra lecture", channel=CHANNELS[4], language=None
)
WEAK = video("weak0000001", "Algebra notes", channel=CHANNELS[3])
FILTERED = {
    "toolong0001": video("toolong0001", "Linear algebra long", duration="PT25M"),
    "tooshort001": video("tooshort001", "Linear algebra short", duration="PT45S"),
    "french00001": video("french00001", "Linear algebra lecture", language="fr"),
    "private0001": video("private0001", "Linear algebra lecture", privacy="private"),
    "livenow0001": video("livenow0001", "Linear algebra lecture", live="live"),
    "noembed0001": video("noembed0001", "Linear algebra lecture", embeddable=False),
    "nodurat0001": video("nodurat0001", "Linear algebra lecture", duration=None),
}


def write_dataset(write_fixture: Callable[..., Path], videos: list[dict[str, Any]]) -> None:
    ids = [v["id"] for v in videos]
    for q, chosen in [(TOPIC, ids), (f"{TOPIC} course lecture", ids[::2])]:
        write_fixture(
            "search_list",
            {"part": "snippet", "q": q, "type": "video", "maxResults": 50},
            {"items": [{"id": {"kind": "youtube#video", "videoId": i}} for i in chosen]},
        )
    write_fixture("videos_list", {"part": "snippet", "id": "dataset"}, {"items": videos})
    write_fixture(
        "channels_list",
        {"part": CHANNEL_PARTS, "mine": "true"},
        {
            "items": [
                {
                    "id": MY_CHANNEL,
                    "snippet": {"title": "Me", "publishedAt": "2020-01-01T00:00:00Z"},
                }
            ]
        },
    )


class CountingProvider:
    """Proxy that counts and records every provider method call."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._inner, name)
        if not callable(target):
            return target

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            return target(*args, **kwargs)

        return wrapper

    def count(self, name: str) -> int:
        return sum(1 for c in self.calls if c[0] == name)


class SpyGuard:
    """Wraps QuotaGuard and records each plan together with the provider call count."""

    def __init__(self, inner: QuotaGuard, provider: CountingProvider) -> None:
        self._inner = inner
        self._provider = provider
        self.checks: list[tuple[list[PlanItem], int]] = []

    def check(self, plan: Any, request_id: str) -> Any:
        self.checks.append((list(plan), len(self._provider.calls)))
        return self._inner.check(plan, request_id)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class Env:
    def __init__(self, conn: sqlite3.Connection, clock: FakeClock, fixture_dir: Path) -> None:
        self.conn = conn
        self.clock = clock
        self.fixture_dir = fixture_dir
        self.provider: CountingProvider | None = None
        self.guard: SpyGuard | None = None

    def service(
        self,
        *,
        env: dict[str, str] | None = None,
        channel_present: bool = True,
        cache: bool = False,
    ) -> PlaylistService:
        settings: Settings = load_settings(env=env or {})
        self.provider = CountingProvider(
            FixtureYouTubeProvider(self.fixture_dir, channel_present=channel_present)
        )
        ledger = QuotaLedger(self.conn, self.clock)
        self.guard = SpyGuard(QuotaGuard(settings.quota, ledger, self.clock), self.provider)
        counter = iter(range(1, 1000))
        return PlaylistService(
            self.provider,  # type: ignore[arg-type]
            self.guard,  # type: ignore[arg-type]
            self.conn,
            self.clock,
            settings,
            cache=Cache(self.conn, self.clock, settings.cache) if cache else None,
            uuid_factory=lambda: uuid.UUID(int=next(counter), version=4),
        )


@pytest.fixture
def env(tmp_path: Path, tmp_fixture_dir: Path) -> Generator[Env, None, None]:
    conn = connect(tmp_path / "p.db")
    migrate(conn)
    try:
        yield Env(conn, FakeClock(NOW), tmp_fixture_dir)
    finally:
        conn.close()


@pytest.fixture
def dataset(write_fixture: Callable[..., Path]) -> Iterator[None]:
    write_dataset(write_fixture, [*GOOD, UNKNOWN_LANG, WEAK, *FILTERED.values()])
    yield


REQ = PlaylistRequest(topic=TOPIC, total_duration_s=7200, max_video_duration_s=1200, language="en")


@pytest.mark.usefixtures("dataset")
def test_stored_proposal_fields(env: Env) -> None:
    p = env.service().propose(REQ)
    assert p.state is ProposalState.PROPOSED
    assert p.expires_at == NOW + timedelta(minutes=15)
    assert re.fullmatch(r"[0-9a-f]{64}", p.items_hash)
    assert p.items_hash == items_hash(REQ, [i.video_id for i in p.items])
    assert p.estimated_cost == 1 + 50 + 50 * len(p.items)
    assert [i.position for i in p.items] == list(range(1, len(p.items) + 1))
    assert all(i.title and i.channel_title for i in p.items)

    stored = load_proposal(env.conn, p.proposal_id)
    assert stored is not None
    assert stored.state is ProposalState.PROPOSED
    assert [i.video_id for i in stored.items] == [i.video_id for i in p.items]
    assert stored.items_hash == p.items_hash
    assert stored.total_s == p.total_s
    assert stored.request == REQ


@pytest.mark.usefixtures("dataset")
def test_feasible_result_is_within_window(env: Env) -> None:
    p = env.service().propose(REQ)
    assert p.feasible is True
    assert 6840 <= p.total_s <= 7560
    assert p.shortfall_message is None
    per_channel: dict[str, int] = {}
    for item in p.items:
        per_channel[item.channel_id] = per_channel.get(item.channel_id, 0) + 1
    assert max(per_channel.values()) <= 3


@pytest.mark.usefixtures("dataset")
def test_hard_filters(env: Env) -> None:
    p = env.service().propose(REQ)
    chosen = {i.video_id for i in p.items}
    assert chosen.isdisjoint(FILTERED)


@pytest.mark.usefixtures("dataset")
def test_unknown_language_kept_and_counted(env: Env) -> None:
    svc = env.service()
    p = svc.propose(REQ)
    assert "unknownlang" in {i.video_id for i in p.items}
    report = svc.constraint_report(p)
    assert any("unknown language" in line and "1" in line for line in report)


@pytest.mark.usefixtures("dataset")
def test_constraint_report_has_one_line_per_constraint(env: Env) -> None:
    svc = env.service()
    report = svc.constraint_report(svc.propose(REQ))
    text = "\n".join(report).lower()
    for word in ["total", "max", "language", "channel"]:
        assert word in text


@pytest.mark.usefixtures("dataset")
def test_guard_checked_before_any_provider_call(env: Env) -> None:
    env.service().propose(REQ)
    assert env.guard is not None
    plan, calls_before = env.guard.checks[0]
    assert calls_before == 0
    counts = {p.endpoint: p.count for p in plan}
    assert counts["search_list"] == 2
    assert 1 <= counts["videos_list"] <= 2
    assert counts["channels_list"] == 1


@pytest.mark.usefixtures("dataset")
def test_guard_rejection_makes_no_provider_call(env: Env) -> None:
    svc = env.service(env={"YTMCP_QUOTA__MACHINE_DAILY_BUDGET": "100"})
    with pytest.raises(QuotaBudgetExceeded):
        svc.propose(REQ)
    assert env.provider is not None
    assert env.provider.calls == []
    assert env.conn.execute("SELECT COUNT(*) FROM playlist_proposal").fetchone()[0] == 0


@pytest.mark.usefixtures("dataset")
def test_search_queries_and_no_language_parameter(env: Env) -> None:
    env.service().propose(REQ)
    assert env.provider is not None
    searches = [c for c in env.provider.calls if c[0] == "search"]
    queries = sorted(c[1][0] if c[1] else c[2]["q"] for c in searches)
    assert queries == [TOPIC, f"{TOPIC} course lecture"]
    for _, _, kwargs in searches:
        assert kwargs.get("language") is None
        assert kwargs.get("max_results", 50) == 50


@pytest.mark.usefixtures("dataset")
def test_no_channel_raises_channel_required(env: Env) -> None:
    with pytest.raises(ChannelRequired):
        env.service(channel_present=False).propose(REQ)
    assert env.conn.execute("SELECT COUNT(*) FROM playlist_proposal").fetchone()[0] == 0


def test_shortfall_never_claims_success(env: Env, write_fixture: Callable[..., Path]) -> None:
    write_dataset(write_fixture, GOOD[:3])
    svc = env.service()
    p = svc.propose(REQ)
    assert p.feasible is False
    assert p.total_s == 1800
    assert p.shortfall_message is not None
    assert p.shortfall_message.startswith("only 30m found under 20 min")
    assert "target met" not in " ".join(svc.constraint_report(p))


def test_empty_result_reports_no_video(env: Env, write_fixture: Callable[..., Path]) -> None:
    write_dataset(write_fixture, list(FILTERED.values()))
    p = env.service().propose(REQ)
    assert p.items == []
    assert p.feasible is False
    assert p.shortfall_message == "no video found under 20 min"


@pytest.mark.usefixtures("dataset")
def test_two_calls_two_ids_same_items(env: Env) -> None:
    svc = env.service()
    a = svc.propose(REQ)
    b = svc.propose(REQ)
    assert a.proposal_id != b.proposal_id
    assert [i.video_id for i in a.items] == [i.video_id for i in b.items]
    assert a.items_hash == b.items_hash


@pytest.mark.usefixtures("dataset")
def test_cache_avoids_second_metadata_fetch(env: Env) -> None:
    svc = env.service(cache=True)
    svc.propose(REQ)
    assert env.provider is not None
    first = env.provider.count("get_videos")
    svc.propose(REQ)
    assert env.provider.count("get_videos") == first


@pytest.mark.usefixtures("dataset")
def test_no_youtube_write(env: Env) -> None:
    env.service().propose(REQ)
    assert env.provider is not None
    assert env.provider.count("create_playlist") == 0
    assert env.provider.count("add_playlist_item") == 0
