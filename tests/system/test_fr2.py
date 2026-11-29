"""System tests for find_similar_channels (B27, FR-2.1 to FR-2.8)."""

import asyncio
import json
import os
import sys
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from similar_helpers import FIXTURES, SimilarEnv
from ytmcp.models import Channel, Subscription
from ytmcp.providers.fixture import FixtureYouTubeProvider

pytestmark = pytest.mark.system

KHAN = "UC4a-Gbdw7vOaccHmFo40b9g"
MIT = "UCEBb1b_L6zDS3xTUrIALZOw"
THREE_B1B = "UCYO_jab_esuFRV4b17AJtAw"
RECORDED = {KHAN, MIT, THREE_B1B}
KHAN_FORMS = [
    f"https://www.youtube.com/channel/{KHAN}",
    "https://www.youtube.com/@khanacademy",
    "https://www.youtube.com/user/khanacademy",
]
CUSTOM_NOTICE = "Channel resolved through a search; use the @handle for a cheaper lookup."
OPEN, CLOSE = "[[UNTRUSTED_YOUTUBE_TEXT]]", "[[/UNTRUSTED_YOUTUBE_TEXT]]"


# --- through the MCP interface on the recorded fixtures -------------------------------


def _payload(result: Any) -> dict[str, Any]:
    texts = [c.text for c in result.content]
    assert len(texts) >= 2, f"expected the summary and envelope blocks, got: {texts}"
    return cast(dict[str, Any], json.loads(texts[1]))


def mcp_calls(tmp_path: Path, *calls: dict[str, Any]) -> list[dict[str, Any]]:
    async def scenario() -> list[dict[str, Any]]:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "ytmcp"],
            env={**os.environ, "YTMCP_PROVIDER": "fixture", "YTMCP_DATA_DIR": str(tmp_path)},
        )
        out = []
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            for args in calls:
                out.append(_payload(await session.call_tool("find_similar_channels", args)))
        return out

    return asyncio.run(asyncio.wait_for(scenario(), timeout=120))


def test_three_url_forms_give_the_same_channel(tmp_path: Path) -> None:
    payloads = mcp_calls(tmp_path / "a", *({"channel": form} for form in KHAN_FORMS))
    first = payloads[0]
    assert first["ok"] is True, first
    expected = [r["channel_id"] for r in first["data"]["results"]]
    assert expected, "expected at least one similar channel"
    for payload in payloads[1:]:
        assert payload["ok"] is True
        assert [r["channel_id"] for r in payload["data"]["results"]] == expected


def test_results_shape_order_and_cold_cost(tmp_path: Path) -> None:
    [payload] = mcp_calls(tmp_path, {"channel": KHAN_FORMS[1]})
    assert payload["ok"] is True
    results = payload["data"]["results"]
    ids = [r["channel_id"] for r in results]
    assert KHAN not in ids
    assert set(ids) <= RECORDED
    scores = [r["score"] for r in results]
    assert scores == sorted(scores, reverse=True)
    for r in results:
        assert isinstance(r["shared_topics"], list)
        assert r["title"].startswith(OPEN) and r["title"].endswith(CLOSE)
        assert 1 <= len(r["example_videos"]) <= 3
        for v in r["example_videos"]:
            assert v["url"] == f"https://www.youtube.com/watch?v={v['video_id']}"
            assert v["title"].startswith(OPEN)
    estimate = payload["quota"]["estimate"]
    assert estimate is not None and 0 < estimate <= 350


def test_custom_url_adds_notice(tmp_path: Path) -> None:
    custom, handle = mcp_calls(
        tmp_path,
        {"channel": "https://www.youtube.com/c/3blue1brown"},
        {"channel": "@3blue1brown"},
    )
    assert custom["ok"] is True
    assert CUSTOM_NOTICE in custom["notices"]
    assert CUSTOM_NOTICE not in handle["notices"]
    assert custom["quota"]["estimate"] <= 350
    ids = [r["channel_id"] for r in custom["data"]["results"]]
    assert THREE_B1B not in ids
    assert ids == [r["channel_id"] for r in handle["data"]["results"]]


# --- service level ------------------------------------------------------------------------


class HiddenSubscribers(FixtureYouTubeProvider):
    """Recorded fixtures, but every channel except the seed hides its subscriber count."""

    def get_channels(self, ids: Any) -> list[Channel]:
        return [
            c if c.id == KHAN else c.model_copy(update={"subscriber_count": None})
            for c in super().get_channels(ids)
        ]


class SubscribedToMit(FixtureYouTubeProvider):
    def __init__(self, fixture_dir: Path) -> None:
        super().__init__(fixture_dir)
        self.subscription_calls = 0

    def list_subscriptions(self, cap: int = 200) -> list[Subscription]:
        self.subscription_calls += 1
        return [
            Subscription(
                channel_id=MIT,
                channel_title="MIT OpenCourseWare",
                subscribed_at=datetime(2025, 1, 1, tzinfo=UTC),
            )
        ]


@pytest.fixture
def env(tmp_path: Path) -> Generator[SimilarEnv, None, None]:
    e = SimilarEnv(tmp_path, FIXTURES)
    try:
        yield e
    finally:
        e.close()


def _service_with(env: SimilarEnv, provider: FixtureYouTubeProvider) -> Any:
    from similar_helpers import CountingProvider
    from ytmcp.services.similarity_service import SimilarityService

    counting = CountingProvider(provider)
    env.provider = counting
    env.service = SimilarityService(
        counting,  # type: ignore[arg-type]
        env.guard,  # type: ignore[arg-type]
        env.service._cache,  # noqa: SLF001
        env.clock,
        env.settings,
    )
    return env.service


def test_url_forms_resolve_to_the_same_seed(env: SimilarEnv) -> None:
    results = [env.service.similar_channels(form, 10) for form in KHAN_FORMS]
    seeds = {r.seed_id for r in results}
    assert seeds == {KHAN}


def test_hidden_subscriber_count_is_handled(env: SimilarEnv) -> None:
    service = _service_with(env, HiddenSubscribers(FIXTURES))
    result = service.similar_channels(KHAN, 10)
    assert result.results
    for match in result.results:
        assert match.scored.components["size"] is None
        assert any("size" in note for note in match.scored.notes)


def test_exclude_subscribed_removes_subscriptions(env: SimilarEnv) -> None:
    provider = SubscribedToMit(FIXTURES)
    service = _service_with(env, provider)
    without = [m.scored.channel_id for m in service.similar_channels(KHAN, 10).results]
    assert provider.subscription_calls == 0
    excluded = [
        m.scored.channel_id
        for m in service.similar_channels(KHAN, 10, exclude_subscribed=True).results
    ]
    assert provider.subscription_calls == 1
    assert MIT not in excluded
    assert [c for c in without if c != MIT] == excluded


def test_shared_topics_and_examples(env: SimilarEnv) -> None:
    result = env.service.similar_channels(KHAN, 10)
    khan_topics = {"/m/01k8wb"}
    for match in result.results:
        assert set(match.shared_topics) == khan_topics & set(match.profile.channel.topic_ids)
        assert 1 <= len(match.examples) <= 3
        assert all(v.channel_id == match.profile.channel.id for v in match.examples)


def test_limit_and_cold_plan(env: SimilarEnv) -> None:
    result = env.service.similar_channels(KHAN, 1)
    assert len(result.results) <= 1
    assert 0 < result.estimated_units <= 350
    assert env.guard.units[0] == result.estimated_units
