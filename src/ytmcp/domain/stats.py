"""Engagement statistics (B29, FR-4). Pure: no I/O, no clock."""

import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

Granularity = Literal["month", "week"]
BUCKETS: tuple[tuple[str, int], ...] = (
    ("<5", 0),
    ("5-10", 300),
    ("10-20", 600),
    ("20-40", 1200),
    ("40+", 2400),
)


@dataclass(frozen=True)
class EngagementItem:
    """One like, playlist item or subscription, with the timestamp used for it."""

    source: str  # like, playlist or subscription
    channel_id: str
    channel_title: str
    category_id: str | None
    duration_s: int | None
    at: datetime
    at_kind: str


def top_channels(items: Iterable[EngagementItem], k: int) -> list[dict[str, Any]]:
    """Likes and playlist items per channel; subscribed channels are marked."""
    counts: dict[str, int] = {}
    titles: dict[str, str] = {}
    subscribed: set[str] = set()
    for it in items:
        titles.setdefault(it.channel_id, it.channel_title)
        counts.setdefault(it.channel_id, 0)
        if it.source == "subscription":
            subscribed.add(it.channel_id)
        else:
            counts[it.channel_id] += 1
    order = sorted(counts, key=lambda c: (-counts[c], titles[c], c))
    return [
        {
            "channel_id": c,
            "title": titles[c],
            "count": counts[c],
            "subscribed": c in subscribed,
        }
        for c in order[:k]
    ]


def category_distribution(
    items: Iterable[EngagementItem], names: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Count and percent (one decimal) per category of likes and playlist items."""
    counts: dict[str | None, int] = {}
    for it in items:
        if it.source != "subscription":
            counts[it.category_id] = counts.get(it.category_id, 0) + 1
    total = sum(counts.values())

    def name(cid: str | None) -> str:
        return names.get(cid, "Unknown") if cid is not None else "Unknown"

    order = sorted(counts, key=lambda c: (-counts[c], name(c), c or ""))
    return [
        {
            "category_id": c,
            "name": name(c),
            "count": counts[c],
            "percent": round(100 * counts[c] / total, 1),
        }
        for c in order
    ]


def _bucket_key(at: datetime, granularity: Granularity) -> tuple[int, int]:
    at = at.astimezone(UTC)
    if granularity == "month":
        return at.year, at.month
    iso = at.isocalendar()
    return iso.year, iso.week


def _label(key: tuple[int, int], granularity: Granularity) -> str:
    return f"{key[0]}-{key[1]:02d}" if granularity == "month" else f"{key[0]}-W{key[1]:02d}"


def _next(key: tuple[int, int], granularity: Granularity) -> tuple[int, int]:
    if granularity == "month":
        y, m = key
        return (y + 1, 1) if m == 12 else (y, m + 1)
    monday = datetime.fromisocalendar(key[0], key[1], 1).replace(tzinfo=UTC)
    return _bucket_key(monday + timedelta(days=7), "week")


def trend(items: Iterable[EngagementItem], granularity: Granularity) -> list[dict[str, Any]]:
    """Items per month (YYYY-MM) or ISO week (YYYY-Www) in UTC, gaps filled with 0."""
    counts: dict[tuple[int, int], int] = {}
    for it in items:
        key = _bucket_key(it.at, granularity)
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return []
    out: list[dict[str, Any]] = []
    key, last = min(counts), max(counts)
    while key <= last:
        out.append({"period": _label(key, granularity), "count": counts.get(key, 0)})
        key = _next(key, granularity)
    return out


def duration_stats(durations_s: Sequence[int]) -> dict[str, Any]:
    """Count, mean, median, quartiles (inclusive) and the five duration buckets."""
    buckets = {name: 0 for name, _ in BUCKETS}
    for d in durations_s:
        name = next(n for n, low in reversed(BUCKETS) if d >= low)
        buckets[name] += 1
    if not durations_s:
        return {"count": 0, "mean": 0, "median": 0, "q1": 0, "q3": 0, "buckets": buckets}
    if len(durations_s) == 1:
        q1 = med = q3 = float(durations_s[0])
    else:
        q1, med, q3 = statistics.quantiles(durations_s, n=4, method="inclusive")
    return {
        "count": len(durations_s),
        "mean": statistics.fmean(durations_s),
        "median": med,
        "q1": q1,
        "q3": q3,
        "buckets": buckets,
    }


def compare_periods(cur: Mapping[str, float], prev: Mapping[str, float]) -> dict[str, Any]:
    """Per metric: current, previous, absolute change and relative change (None if prev is 0)."""
    out: dict[str, Any] = {}
    for metric, c in cur.items():
        p = prev.get(metric, 0)
        out[metric] = {
            "current": c,
            "previous": p,
            "abs_change": c - p,
            "rel_change": (c - p) / p if p else None,
        }
    return out
