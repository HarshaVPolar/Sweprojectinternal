"""Shared setup for the B26 similar-videos and summary tests."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ytmcp.config import load_settings
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.models import PlanItem
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.services.quota_guard import QuotaGuard
from ytmcp.services.similarity_service import SimilarityService

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "youtube"


def recorded_videos() -> dict[str, dict[str, Any]]:
    """Every video item in the recorded fixtures, by id."""
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(FIXTURES.glob("videos_list__*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("status", 200) < 400:
            for item in data["response"].get("items", []):
                out.setdefault(item["id"], item)
    return out


def recorded_seed() -> str:
    """First result of the recorded 'linear algebra' search that has tags."""
    videos = recorded_videos()
    for path in sorted(FIXTURES.glob("search_list__*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["args"].get("q") == "linear algebra":
            for item in data["response"]["items"]:
                vid = item["id"]["videoId"]
                if videos.get(vid, {}).get("snippet", {}).get("tags"):
                    return str(vid)
    raise AssertionError("no recorded linear algebra seed with tags")


def is_linear_algebra(item: dict[str, Any]) -> bool:
    snippet = item.get("snippet", {})
    text = " ".join([snippet.get("title", ""), *snippet.get("tags", [])]).lower()
    return "linear" in text or "algebra" in text


def raw_video(
    vid: str,
    title: str,
    *,
    tags: list[str] | None = None,
    description: str = "",
    duration: str = "PT10M",
    channel: str = "UC" + "a" * 22,
    language: str | None = "en",
    privacy: str = "public",
    live: str = "none",
    published: str = "2024-05-01T10:00:00Z",
) -> dict[str, Any]:
    snippet: dict[str, Any] = {
        "publishedAt": published,
        "channelId": channel,
        "channelTitle": "Channel",
        "title": title,
        "description": description,
        "tags": tags if tags is not None else ["linear algebra", "matrices"],
        "categoryId": "27",
        "liveBroadcastContent": live,
    }
    if language is not None:
        snippet["defaultAudioLanguage"] = language
    return {
        "id": vid,
        "snippet": snippet,
        "contentDetails": {"duration": duration},
        "status": {"privacyStatus": privacy, "embeddable": True},
    }


def write_videos(fixture_dir: Path, items: list[dict[str, Any]]) -> None:
    payload = {
        "method": "videos_list",
        "args": {"part": "x", "id": "set"},
        "response": {"items": items},
    }
    (fixture_dir / "videos_list__synthetic0000.json").write_text(json.dumps(payload))


class CountingProvider:
    """Proxy that records every provider method call."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._inner, name)
        if not callable(target):
            return target

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            return target(*args, **kwargs)

        return wrapper


class SpyGuard:
    """Records the estimated units of every checked plan."""

    def __init__(self, inner: QuotaGuard) -> None:
        self._inner = inner
        self.units: list[int] = []

    def check(self, plan: list[PlanItem], request_id: str) -> Any:
        self.units.append(self._inner.estimate(plan))
        return self._inner.check(plan, request_id)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class SimilarEnv:
    def __init__(self, tmp_path: Path, fixture_dir: Path) -> None:
        self.conn: sqlite3.Connection = connect(tmp_path / "s.db")
        migrate(self.conn)
        self.clock = FakeClock(NOW)
        self.settings = load_settings(env={})
        self.provider = CountingProvider(FixtureYouTubeProvider(fixture_dir))
        self.guard = SpyGuard(
            QuotaGuard(self.settings.quota, QuotaLedger(self.conn, self.clock), self.clock)
        )
        self.service = SimilarityService(
            self.provider,  # type: ignore[arg-type]
            self.guard,  # type: ignore[arg-type]
            Cache(self.conn, self.clock, self.settings.cache),
            self.clock,
            self.settings,
        )

    def close(self) -> None:
        self.conn.close()
