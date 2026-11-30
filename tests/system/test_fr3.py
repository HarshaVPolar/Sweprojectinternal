"""System tests for recommend_videos (B28, FR-3.1 to FR-3.7, BR-3)."""

import asyncio
import json
import os
import shutil
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from similar_helpers import FIXTURES, NOW, SpyGuard
from ytmcp.config import load_settings
from ytmcp.errors import AuthRequired, EmptyProfile
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.services.quota_guard import QuotaGuard
from ytmcp.services.recommendation_service import RecFilters, RecommendationService

pytestmark = pytest.mark.system

OPEN, CLOSE = "[[UNTRUSTED_YOUTUBE_TEXT]]", "[[/UNTRUSTED_YOUTUBE_TEXT]]"
USER_FILES = {"videos_list": "myRating", "subscriptions_list": "mine", "playlists_list": "mine"}


def _user_ids() -> tuple[set[str], set[str]]:
    liked: set[str] = set()
    in_playlists: set[str] = set()
    for path in FIXTURES.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data["response"].get("items", [])
        if data["method"] == "videos_list" and data["args"].get("myRating"):
            liked |= {i["id"] for i in items}
        if data["method"] == "playlist_items_list" and data["args"]["playlistId"].startswith("PL"):
            for i in items:
                cd = i.get("contentDetails", {})
                in_playlists.add(cd.get("videoId") or i["snippet"]["resourceId"]["videoId"])
    return liked, in_playlists


class SearchSpy:
    """Provider proxy that remembers every video id the searches returned."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.searched: set[str] = set()

    def search(self, *args: Any, **kwargs: Any) -> Any:
        out = self._inner.search(*args, **kwargs)
        self.searched |= set(out)
        return out

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class Env:
    def __init__(self, tmp_path: Path, fixture_dir: Path = FIXTURES, provider: Any = None) -> None:
        self.conn: sqlite3.Connection = connect(tmp_path / "r.db")
        migrate(self.conn)
        clock = FakeClock(NOW)
        self.settings = load_settings(env={})
        self.provider = SearchSpy(provider or FixtureYouTubeProvider(fixture_dir))
        self.guard = SpyGuard(QuotaGuard(self.settings.quota, QuotaLedger(self.conn, clock), clock))
        self.service = RecommendationService(
            self.provider,  # type: ignore[arg-type]
            self.guard,  # type: ignore[arg-type]
            Cache(self.conn, clock, self.settings.cache),
            clock,
            self.settings,
        )


@pytest.fixture
def env(tmp_path: Path) -> Any:
    e = Env(tmp_path)
    yield e
    e.conn.close()


ALL = ["likes", "playlists", "subscriptions"]


def test_excludes_liked_and_playlist_videos(env: Env) -> None:
    liked, in_playlists = _user_ids()
    res = env.service.recommend(10, ALL, None)
    ids = {r.video.id for r in res.results}
    assert res.results
    assert env.provider.searched & (liked | in_playlists), "searches must surface user videos"
    assert not ids & liked
    assert not ids & in_playlists


def test_at_most_two_per_channel_in_top_ten(env: Env) -> None:
    res = env.service.recommend(10, ALL, None)
    counts = Counter(r.video.channel_id for r in res.results[:10])
    assert max(counts.values()) <= 2


def test_every_result_has_a_short_because_line(env: Env) -> None:
    for r in env.service.recommend(10, ALL, None).results:
        assert 1 <= len(r.because) <= 3
        assert all(isinstance(t, str) and t for t in r.because)


def test_scores_in_range_and_plan_fits_budget(env: Env) -> None:
    res = env.service.recommend(10, ALL, None)
    assert all(0.0 <= r.score <= 1.0 for r in res.results)
    assert env.guard.units and max(env.guard.units) <= 250


def test_sources_change_the_result(env: Env) -> None:
    every = [r.video.id for r in env.service.recommend(10, ALL, None).results]
    likes_only = [r.video.id for r in env.service.recommend(10, ["likes"], None).results]
    assert every != likes_only


def test_filters_apply(env: Env) -> None:
    res = env.service.recommend(10, ALL, RecFilters(max_duration_s=600))
    assert all(r.video.duration_s is not None and r.video.duration_s <= 600 for r in res.results)


def test_no_profile_raises_empty_profile(tmp_path: Path) -> None:
    variant = tmp_path / "fx"
    shutil.copytree(FIXTURES, variant)
    for path in variant.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        flag = USER_FILES.get(data["method"])
        if flag and data["args"].get(flag):
            data["response"]["items"] = []
            data["response"].pop("nextPageToken", None)
            path.write_text(json.dumps(data), encoding="utf-8")
    e = Env(tmp_path, variant)
    with pytest.raises(EmptyProfile):
        e.service.recommend(10, ALL, None)
    e.conn.close()


def test_no_authorisation_raises_auth_required(tmp_path: Path) -> None:
    class NoAuth:
        def __getattr__(self, name: str) -> Any:
            def refuse(*args: Any, **kwargs: Any) -> Any:
                raise AuthRequired()

            return refuse

    e = Env(tmp_path, provider=NoAuth())
    with pytest.raises(AuthRequired):
        e.service.recommend(10, ALL, None)
    e.conn.close()


# --- through the MCP interface ----------------------------------------------------------


def _call(tmp_path: Path, extra_env: dict[str, str], args: dict[str, Any]) -> dict[str, Any]:
    async def scenario() -> dict[str, Any]:
        server_env = {k: v for k, v in os.environ.items() if k != "YT_API_KEY"}
        server_env.update({"YTMCP_DATA_DIR": str(tmp_path), **extra_env})
        params = StdioServerParameters(command=sys.executable, args=["-m", "ytmcp"], env=server_env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            result = await session.call_tool("recommend_videos", args)
            texts = [c.text for c in result.content]
            return cast(dict[str, Any], json.loads(texts[1]))

    return asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_tool_returns_wrapped_results(tmp_path: Path) -> None:
    liked, in_playlists = _user_ids()
    payload = _call(tmp_path, {"YTMCP_PROVIDER": "fixture"}, {"limit": 10})
    assert payload["ok"] is True, payload
    results = payload["data"]["results"]
    assert results
    for r in results:
        assert set(r) == {"video_id", "title", "channel", "score", "because"}
        assert r["video_id"] not in liked | in_playlists
        assert r["title"].startswith(OPEN) and r["title"].endswith(CLOSE)
        assert 1 <= len(r["because"]) <= 3
        assert all(t.startswith(OPEN) and t.endswith(CLOSE) for t in r["because"])


def test_tool_without_authorisation_is_auth_required(tmp_path: Path) -> None:
    unreachable = "http://127.0.0.1:9"
    extra = {"YTMCP_PROVIDER": "live", "HTTP_PROXY": unreachable, "HTTPS_PROXY": unreachable}
    payload = _call(tmp_path, extra, {"limit": 5})
    assert payload["ok"] is False
    assert payload["error"]["code"] == "AUTH_REQUIRED"
