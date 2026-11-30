"""Unit tests for the engagement statistics (B29, FR-4), hand-computed."""

from datetime import UTC, datetime

import pytest

from ytmcp.domain.stats import (
    EngagementItem,
    category_distribution,
    compare_periods,
    duration_stats,
    top_channels,
    trend,
)

pytestmark = pytest.mark.unit

A, B, C = "UC" + "a" * 22, "UC" + "b" * 22, "UC" + "c" * 22


def item(
    source: str,
    channel: str = A,
    title: str = "Alpha",
    category: str | None = "27",
    duration: int | None = 600,
    at: datetime = datetime(2026, 3, 10, tzinfo=UTC),
) -> EngagementItem:
    kind = {"like": "published", "playlist": "added", "subscription": "subscribed"}[source]
    return EngagementItem(source, channel, title, category, duration, at, kind)


# --- duration_stats -----------------------------------------------------------------------


def test_duration_buckets_at_the_boundaries() -> None:
    stats = duration_stats([299, 300, 599, 600, 1199, 1200, 2399, 2400])
    assert stats["buckets"] == {"<5": 1, "5-10": 2, "10-20": 2, "20-40": 2, "40+": 1}


def test_quartiles_inclusive() -> None:
    stats = duration_stats([60, 120, 180, 240, 300])
    assert stats["count"] == 5
    assert stats["mean"] == pytest.approx(180)
    assert (stats["q1"], stats["median"], stats["q3"]) == (120, 180, 240)


def test_duration_empty_gives_zeros() -> None:
    stats = duration_stats([])
    assert stats["count"] == 0
    assert stats["mean"] == stats["median"] == stats["q1"] == stats["q3"] == 0
    assert set(stats["buckets"].values()) == {0}


def test_duration_single_value() -> None:
    stats = duration_stats([400])
    assert (stats["q1"], stats["median"], stats["q3"]) == (400, 400, 400)


# --- top_channels -------------------------------------------------------------------------


def test_top_channels_counts_likes_and_playlists_and_marks_subscriptions() -> None:
    items = [
        item("like", A, "Alpha"),
        item("playlist", A, "Alpha"),
        item("like", B, "Bravo"),
        item("like", C, "Charlie"),
        item("subscription", B, "Bravo"),
    ]
    got = top_channels(items, 10)
    assert [(c["channel_id"], c["count"], c["subscribed"]) for c in got] == [
        (A, 2, False),
        (B, 1, True),
        (C, 1, False),
    ]
    assert got[0]["title"] == "Alpha"
    assert len(top_channels(items, 1)) == 1


def test_top_channels_ties_by_title_then_id() -> None:
    items = [item("like", B, "Same"), item("like", A, "Same"), item("like", C, "Aardvark")]
    assert [c["channel_id"] for c in top_channels(items, 3)] == [C, A, B]


# --- category_distribution ----------------------------------------------------------------


def test_category_percentages_and_unknown_name() -> None:
    items = [
        item("like", category="27"),
        item("like", category="27"),
        item("playlist", category="10"),
        item("like", category=None),
        item("subscription", category=None),  # subscriptions carry no category
    ]
    got = category_distribution(items, {"27": "Education", "10": "Music"})
    # Sorted by count descending, then name.
    assert [(e["category_id"], e["name"], e["count"]) for e in got] == [
        ("27", "Education", 2),
        ("10", "Music", 1),
        (None, "Unknown", 1),
    ]
    assert [e["percent"] for e in got] == [50.0, 25.0, 25.0]
    three = category_distribution([item("like", category=c) for c in "123"], {})
    assert sum(e["percent"] for e in three) == pytest.approx(100, abs=0.2)
    assert category_distribution([], {}) == []


# --- trend --------------------------------------------------------------------------------


def test_trend_by_month_fills_gaps() -> None:
    items = [
        item("like", at=datetime(2026, 1, 5, tzinfo=UTC)),
        item("playlist", at=datetime(2026, 4, 1, tzinfo=UTC)),
        item("like", at=datetime(2026, 4, 30, 23, 59, tzinfo=UTC)),
    ]
    assert trend(items, "month") == [
        {"period": "2026-01", "count": 1},
        {"period": "2026-02", "count": 0},
        {"period": "2026-03", "count": 0},
        {"period": "2026-04", "count": 2},
    ]


def test_trend_by_iso_week_across_new_year() -> None:
    items = [
        item("like", at=datetime(2025, 12, 22, tzinfo=UTC)),  # 2025-W52
        item("like", at=datetime(2026, 1, 5, tzinfo=UTC)),  # 2026-W02
    ]
    assert trend(items, "week") == [
        {"period": "2025-W52", "count": 1},
        {"period": "2026-W01", "count": 0},
        {"period": "2026-W02", "count": 1},
    ]
    assert trend([], "month") == []


# --- compare_periods ----------------------------------------------------------------------


def test_compare_periods_with_zero_previous() -> None:
    got = compare_periods({"likes": 10, "playlist_items": 3}, {"likes": 8, "playlist_items": 0})
    assert got["likes"] == {
        "current": 10,
        "previous": 8,
        "abs_change": 2,
        "rel_change": pytest.approx(0.25),
    }
    assert got["playlist_items"]["rel_change"] is None
    assert got["playlist_items"]["abs_change"] == 3
