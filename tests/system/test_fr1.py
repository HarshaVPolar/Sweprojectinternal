"""System tests for find_similar_videos and summarise_video (B26, FR-1.1 to FR-1.12, SK-4)."""

import asyncio
import json
import os
import re
import sys
from collections.abc import Generator
from datetime import date
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from similar_helpers import (
    FIXTURES,
    SimilarEnv,
    is_linear_algebra,
    raw_video,
    recorded_seed,
    recorded_videos,
    write_videos,
)
from ytmcp.errors import InvalidId, NotFoundOrPrivate
from ytmcp.services.similarity_service import VideoFilters

pytestmark = pytest.mark.system

OPEN, CLOSE = "[[UNTRUSTED_YOUTUBE_TEXT]]", "[[/UNTRUSTED_YOUTUBE_TEXT]]"
COMPONENT_KEYS = {"text", "tag", "category", "duration", "language"}


# --- through the MCP interface on the recorded fixtures -------------------------------


def _payload(result: Any) -> dict[str, Any]:
    texts = [c.text for c in result.content]
    assert len(texts) >= 2, f"expected the summary and envelope blocks, got: {texts}"
    return cast(dict[str, Any], json.loads(texts[1]))


def mcp_calls(tmp_path: Path, *calls: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
    async def scenario() -> list[dict[str, Any]]:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "ytmcp"],
            env={**os.environ, "YTMCP_PROVIDER": "fixture", "YTMCP_DATA_DIR": str(tmp_path)},
        )
        out = []
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            for name, args in calls:
                out.append(_payload(await session.call_tool(name, args)))
        return out

    return asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_top5_are_linear_algebra_and_repeat_is_identical(tmp_path: Path) -> None:
    seed = recorded_seed()
    args = {"video": seed, "limit": 5}
    first, second = mcp_calls(
        tmp_path, ("find_similar_videos", args), ("find_similar_videos", args)
    )
    assert first["ok"] is True, first
    results = first["data"]["results"]
    assert len(results) == 5
    videos = recorded_videos()
    for r in results:
        assert r["video_id"] != seed
        assert is_linear_algebra(videos[r["video_id"]]), r["video_id"]
        assert set(r["components"]) == COMPONENT_KEYS
        assert r["url"] == f"https://www.youtube.com/watch?v={r['video_id']}"
        assert re.fullmatch(r"\d+:\d{2}", r["duration_mmss"])
        assert r["title"].startswith(OPEN) and r["title"].endswith(CLOSE)
        assert r["channel"].startswith(OPEN) and r["channel"].endswith(CLOSE)
    scores = [r["score"] for r in results]
    assert scores == sorted(scores, reverse=True)

    assert second["ok"] is True
    assert [r["video_id"] for r in second["data"]["results"]] == [r["video_id"] for r in results]
    assert second["quota"]["spent"] == 0


def test_url_input_and_errors(tmp_path: Path) -> None:
    seed = recorded_seed()
    by_url, unknown, malformed, summary = mcp_calls(
        tmp_path,
        ("find_similar_videos", {"video": f"https://www.youtube.com/watch?v={seed}", "limit": 3}),
        ("find_similar_videos", {"video": "zzzzzzzzzzz"}),
        ("find_similar_videos", {"video": "not a video!"}),
        ("summarise_video", {"video": seed}),
    )
    assert by_url["ok"] is True and len(by_url["data"]["results"]) == 3
    assert unknown["ok"] is False and unknown["error"]["code"] == "NOT_FOUND_OR_PRIVATE"
    assert malformed["ok"] is False and malformed["error"]["code"] == "INVALID_ID"

    assert summary["ok"] is True
    data = summary["data"]
    assert data["video_id"] == seed
    assert data["basis"] == "metadata"
    assert "metadata" in summary["summary"].lower()
    assert len(data["tags"]) <= 10
    assert len(data["description_excerpt"]) <= 300 + len(OPEN) + len(CLOSE) + 2
    assert isinstance(data["chapters"], list)
    date.fromisoformat(data["published"])
    assert data["title"].startswith(OPEN)


# --- service level ------------------------------------------------------------------------


@pytest.fixture
def recorded(tmp_path: Path) -> Generator[SimilarEnv, None, None]:
    env = SimilarEnv(tmp_path, FIXTURES)
    try:
        yield env
    finally:
        env.close()


@pytest.fixture
def synthetic(tmp_path: Path, tmp_fixture_dir: Path) -> Generator[SimilarEnv, None, None]:
    env = SimilarEnv(tmp_path, tmp_fixture_dir)
    try:
        yield env
    finally:
        env.close()


def test_second_run_costs_zero_units_and_no_calls(recorded: SimilarEnv) -> None:
    seed = recorded_seed()
    first = recorded.service.similar_videos(seed, 10)
    calls_after_first = len(recorded.provider.calls)
    assert recorded.guard.units[0] > 0
    second = recorded.service.similar_videos(seed, 10)
    assert recorded.guard.units[-1] == 0
    assert len(recorded.provider.calls) == calls_after_first
    assert [s.video_id for _, s in second.results] == [s.video_id for _, s in first.results]


def test_malformed_id_makes_no_provider_call(recorded: SimilarEnv) -> None:
    with pytest.raises(InvalidId):
        recorded.service.similar_videos("not a video!", 10)
    with pytest.raises(InvalidId):
        recorded.service.summarise("https://evil.example/watch?v=abc")
    assert recorded.provider.calls == []


def test_unknown_seed_is_not_found(recorded: SimilarEnv) -> None:
    with pytest.raises(NotFoundOrPrivate):
        recorded.service.similar_videos("zzzzzzzzzzz", 10)


def test_filters_and_dropped_videos(synthetic: SimilarEnv, tmp_fixture_dir: Path) -> None:
    other = "UC" + "b" * 22
    write_videos(
        tmp_fixture_dir,
        [
            raw_video("seed0000001", "Linear algebra matrices"),
            raw_video("keep0000001", "Linear algebra matrices lecture"),
            raw_video("toolong0001", "Linear algebra matrices long", duration="PT40M"),
            raw_video("french00001", "Linear algebra matrices", language="fr"),
            raw_video("old00000001", "Linear algebra matrices", published="2019-01-01T00:00:00Z"),
            raw_video("excluded001", "Linear algebra matrices", channel=other),
            raw_video("private0001", "Linear algebra matrices", privacy="private"),
            raw_video("livenow0001", "Linear algebra matrices", live="live"),
        ],
    )
    filters = VideoFilters(
        max_duration_s=1800,
        language="en",
        published_after=date(2020, 1, 1),
        exclude_channels=frozenset({other}),
    )
    result = synthetic.service.similar_videos("seed0000001", 10, filters)
    assert [v.id for v, _ in result.results] == ["keep0000001"]
    unfiltered = synthetic.service.similar_videos("seed0000001", 10)
    ids = {v.id for v, _ in unfiltered.results}
    assert "seed0000001" not in ids
    assert ids.isdisjoint({"private0001", "livenow0001"})
    assert {"toolong0001", "french00001", "old00000001", "excluded001"} <= ids


def test_limit_caps_results(synthetic: SimilarEnv, tmp_fixture_dir: Path) -> None:
    write_videos(
        tmp_fixture_dir,
        [raw_video("seed0000001", "Linear algebra")]
        + [raw_video(f"cand000000{i}", f"Linear algebra part {i}") for i in range(1, 8)],
    )
    assert len(synthetic.service.similar_videos("seed0000001", 3).results) == 3


DESC_3 = "Course notes.\n0:00 Introduction\n4:05 Vectors\n1:02:03 Matrices\nThanks"
DESC_2 = "0:00 Introduction\n4:05 Vectors\n"
DESC_UNORDERED = "0:00 Intro\n9:00 Late\n4:05 Early\n"


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        (DESC_3, [(0, "Introduction"), (245, "Vectors"), (3723, "Matrices")]),
        (DESC_2, []),
        (DESC_UNORDERED, []),
        ("", []),
    ],
)
def test_summary_chapters(
    synthetic: SimilarEnv,
    tmp_fixture_dir: Path,
    description: str,
    expected: list[tuple[int, str]],
) -> None:
    write_videos(tmp_fixture_dir, [raw_video("chapters001", "Lecture", description=description)])
    summary = synthetic.service.summarise("chapters001")
    assert summary.video.id == "chapters001"
    assert summary.chapters == expected
