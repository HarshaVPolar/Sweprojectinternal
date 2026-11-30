"""Engagement analysis of the user's own library (B29, FR-4). All analysis is local."""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ytmcp.config import Settings
from ytmcp.domain.stats import (
    EngagementItem,
    Granularity,
    category_distribution,
    compare_periods,
    duration_stats,
    top_channels,
    trend,
)
from ytmcp.errors import InvalidParameter
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import Clock
from ytmcp.models import PlanItem
from ytmcp.providers.base import YouTubeProvider
from ytmcp.services.quota_guard import QuotaGuard

LIMITATIONS = (
    "Data limits: YouTube does not provide watch history, and liked videos have no like "
    "timestamps, so trends for likes use the video publication date."
)
TIMESTAMP_USED = {
    "likes": "video publication time",
    "playlists": "time the item was added to the playlist",
    "subscriptions": "subscription time",
}
EMPTY_NOTICE = "No activity in this period."
ALL_NOTICE = "Period 'all' has no previous period, so there is no comparison."
PERIOD_DAYS = {"last_30d": 30, "last_90d": 90, "last_365d": 365, "all": None}
DIMENSIONS = ("channels", "categories", "trend", "duration")
PAGE_SIZE = 50
MAX_PLAYLISTS = 10
CATEGORIES_KEY = "categories:US"
METRICS = {"like": "likes", "playlist": "playlist_items", "subscription": "subscriptions"}


@dataclass(frozen=True)
class EngagementReport:
    period: str
    start: datetime | None
    end: datetime
    statistics: dict[str, Any]
    comparison: dict[str, Any] | None
    timestamp_used: dict[str, str]
    limitations: str
    notices: list[str]
    narrative: str


def _pages(n: int) -> int:
    return math.ceil(n / PAGE_SIZE)


class EngagementService:
    """Reads likes, playlists and subscriptions once, then computes every statistic locally."""

    def __init__(
        self,
        provider: YouTubeProvider,
        guard: QuotaGuard,
        cache: Cache,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self._provider = provider
        self._guard = guard
        self._cache = cache
        self._clock = clock
        self._settings = settings

    def _plan(self) -> list[PlanItem]:
        cap = self._settings.taste.source_cap
        plan = [
            PlanItem(endpoint="videos_list", count=_pages(cap)),
            PlanItem(endpoint="subscriptions_list", count=_pages(cap)),
            PlanItem(endpoint="playlists_list", count=1),
            PlanItem(endpoint="playlist_items_list", count=MAX_PLAYLISTS),
            PlanItem(endpoint="videos_list", count=_pages(cap)),
        ]
        if self._cache.get(CATEGORIES_KEY, "categories") is None:
            plan.append(PlanItem(endpoint="video_categories_list", count=1))
        return plan

    def _categories(self) -> dict[str, str]:
        cached = self._cache.get(CATEGORIES_KEY, "categories")
        if cached is not None:
            return {str(k): str(v) for k, v in cached["names"].items()}
        names = self._provider.video_categories("US")
        self._cache.put(CATEGORIES_KEY, "categories", {"names": names})
        return names

    def _items(self) -> list[EngagementItem]:
        cap = self._settings.taste.source_cap
        items = [
            EngagementItem(
                "like",
                v.channel_id,
                v.channel_title,
                v.category_id,
                v.duration_s,
                v.published_at,
                "published",
            )
            for v in self._provider.list_liked(cap)
        ]
        added: dict[str, datetime] = {}
        for pl in self._provider.list_playlists(cap)[:MAX_PLAYLISTS]:
            for it in self._provider.list_playlist_items(pl.id, cap):
                if len(added) < cap:
                    added.setdefault(it.video_id, it.added_at)
        for v in self._provider.get_videos(list(added)):
            items.append(
                EngagementItem(
                    "playlist",
                    v.channel_id,
                    v.channel_title,
                    v.category_id,
                    v.duration_s,
                    added[v.id],
                    "added",
                )
            )
        for s in self._provider.list_subscriptions(cap):
            items.append(
                EngagementItem(
                    "subscription",
                    s.channel_id,
                    s.channel_title,
                    None,
                    None,
                    s.subscribed_at,
                    "subscribed",
                )
            )
        return items

    @staticmethod
    def _within(
        items: Sequence[EngagementItem], start: datetime | None, end: datetime
    ) -> list[EngagementItem]:
        return [i for i in items if (start is None or i.at >= start) and i.at < end]

    @staticmethod
    def _totals(items: Sequence[EngagementItem]) -> dict[str, float]:
        out = {m: 0.0 for m in METRICS.values()}
        for i in items:
            out[METRICS[i.source]] += 1
        return {k: int(v) for k, v in out.items()}

    @staticmethod
    def _validate(
        period: str, compare_to: str, dimensions: Sequence[str], top_k: int, granularity: str
    ) -> tuple[list[str], Granularity]:
        if period not in PERIOD_DAYS:
            raise InvalidParameter("period must be last_30d, last_90d, last_365d or all.")
        if compare_to not in ("previous_period", "none"):
            raise InvalidParameter("compare_to must be previous_period or none.")
        dims = [d for d in DIMENSIONS if d in dimensions]
        if not dims or len(dims) != len(set(dimensions)):
            raise InvalidParameter("dimensions must name channels, categories, trend or duration.")
        if not 1 <= top_k <= 50 or granularity not in ("month", "week"):
            raise InvalidParameter("top_k must be 1 to 50 and granularity month or week.")
        gran: Granularity = "month" if granularity == "month" else "week"

        return dims, gran

    @staticmethod
    def _statistics(
        cur: Sequence[EngagementItem],
        dims: Sequence[str],
        names: dict[str, str],
        top_k: int,
        gran: Granularity,
    ) -> dict[str, Any]:
        stats: dict[str, Any] = {}
        if "channels" in dims:
            stats["channels"] = top_channels(cur, top_k)
        if "categories" in dims:
            stats["categories"] = category_distribution(cur, names)
        if "trend" in dims:
            stats["trend"] = trend(cur, gran)
        if "duration" in dims:
            stats["duration"] = duration_stats(
                [
                    i.duration_s
                    for i in cur
                    if i.source != "subscription" and i.duration_s is not None
                ]
            )

        return stats

    def analyse(
        self,
        period: str,
        compare_to: str,
        dimensions: Sequence[str],
        top_k: int,
        granularity: str = "month",
    ) -> EngagementReport:
        """Statistics for the requested dimensions over one period (FR-4)."""
        dims, gran = self._validate(period, compare_to, dimensions, top_k, granularity)
        self._guard.check(self._plan(), str(uuid.uuid4()))
        every = self._items()
        names = self._categories() if "categories" in dims else {}

        end = self._clock.now()
        days = PERIOD_DAYS[period]
        start = end - timedelta(days=days) if days else None
        cur = self._within(every, start, end)

        stats = self._statistics(cur, dims, names, top_k, gran)

        notices: list[str] = []
        comparison: dict[str, Any] | None = None
        if start is None:
            notices.append(ALL_NOTICE)
        elif compare_to == "previous_period":
            prev = self._within(every, start - (end - start), start)
            comparison = compare_periods(self._totals(cur), self._totals(prev))
        if not cur:
            notices.append(EMPTY_NOTICE)

        return EngagementReport(
            period=period,
            start=start,
            end=end,
            statistics=stats,
            comparison=comparison,
            timestamp_used=dict(TIMESTAMP_USED),
            limitations=LIMITATIONS,
            notices=notices,
            narrative=self._narrative(period, self._totals(cur), comparison),
        )

    @staticmethod
    def _narrative(period: str, totals: dict[str, float], comparison: dict[str, Any] | None) -> str:
        label = (
            "all time"
            if period == "all"
            else period.replace("last_", "the last ").replace("d", " days")
        )
        text = (
            f"Over {label}: {totals['likes']} liked videos, {totals['playlist_items']} playlist "
            f"items and {totals['subscriptions']} new subscriptions."
        )
        if comparison is not None:
            change = comparison["likes"]["abs_change"]
            text += f" Likes changed by {change:+} against the previous period."
        return text
