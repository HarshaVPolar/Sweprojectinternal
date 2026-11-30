"""Unit tests for the taste profile and MMR (B28, docs/design/scoring.md section 7)."""

import math
from datetime import UTC, datetime, timedelta

import pytest

from ytmcp.domain.taste_profile import build_taste_profile, mmr_select
from ytmcp.models import ScoredVideo, TextDoc

pytestmark = pytest.mark.unit

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
W = {"likes": 0.5, "playlists": 0.3, "subscriptions": 0.2}


def doc(i: str, title: str) -> TextDoc:
    return TextDoc(id=i, title=title)


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


def profile(sources: dict[str, list[tuple[TextDoc, datetime]]], top_n: int = 20):  # type: ignore[no-untyped-def]
    return build_taste_profile(sources, NOW, W, 180, top_n=top_n)


@pytest.mark.parametrize(("days", "expected"), [(0, 1.0), (90, 0.7071), (180, 0.5), (360, 0.25)])
def test_decay_values(days: int, expected: float) -> None:
    # Two one-term docs with equal idf: the centroid ratio is the decay of the older one.
    p = profile({"likes": [(doc("a", "alpha"), ago(0)), (doc("b", "bravo"), ago(days))]})
    assert p.vector["bravo"] / p.vector["alpha"] == pytest.approx(expected, abs=1e-4)


def test_future_time_counts_as_age_zero() -> None:
    p = profile({"likes": [(doc("a", "alpha"), ago(0)), (doc("b", "bravo"), ago(-30))]})
    assert p.vector["bravo"] == pytest.approx(p.vector["alpha"])


def test_centroid_of_two_sources_is_weighted_and_normalised() -> None:
    p = profile(
        {
            "likes": [(doc("a", "alpha"), ago(0))],
            "playlists": [(doc("b", "bravo"), ago(0))],
            "subscriptions": [],
        }
    )
    norm = math.hypot(0.5, 0.3)
    assert p.vector["alpha"] == pytest.approx(0.5 / norm)
    assert p.vector["bravo"] == pytest.approx(0.3 / norm)
    assert math.sqrt(sum(v * v for v in p.vector.values())) == pytest.approx(1.0)
    assert p.source_counts == {"likes": 1, "playlists": 1, "subscriptions": 0}


def test_empty_source_is_renormalised_away() -> None:
    only = profile({"playlists": [(doc("b", "bravo"), ago(0))], "likes": []})
    assert only.vector == pytest.approx({"bravo": 1.0})
    two = profile(
        {
            "likes": [],
            "playlists": [(doc("b", "bravo"), ago(0))],
            "subscriptions": [(doc("c", "charlie"), ago(0))],
        }
    )
    norm = math.hypot(0.3, 0.2)
    assert two.vector["bravo"] == pytest.approx(0.3 / norm)
    assert two.vector["charlie"] == pytest.approx(0.2 / norm)


def test_top_terms_by_weight_then_alphabetical() -> None:
    p = profile(
        {
            "likes": [
                (doc("a", "zulu"), ago(0)),
                (doc("b", "alpha"), ago(0)),
                (doc("c", "mike"), ago(180)),
            ]
        },
        top_n=2,
    )
    assert p.top_terms == ["alpha", "zulu"]  # equal weights: alphabetical; mike is lighter
    assert (
        len(
            profile({"likes": [(doc(str(i), f"term{i:02d}"), ago(0)) for i in range(30)]}).top_terms
        )
        == 20
    )


def test_all_sources_empty_raises_value_error() -> None:
    with pytest.raises(ValueError):
        profile({"likes": [], "playlists": [], "subscriptions": []})
    with pytest.raises(ValueError):
        profile({})


def sv(vid: str, score: float) -> ScoredVideo:
    return ScoredVideo(video_id=vid.ljust(11, "0"), score=score)


def vid(v: str) -> str:
    return v.ljust(11, "0")


def test_mmr_lambda_formula_prefers_diversity() -> None:
    cands = [sv("a", 0.9), sv("b", 0.85), sv("c", 0.5)]
    vectors = {vid("a"): {"x": 1.0}, vid("b"): {"x": 1.0}, vid("c"): {"y": 1.0}}
    channel_of = {vid("a"): "A", vid("b"): "B", vid("c"): "C"}
    # Round 2: b = 0.7*0.85 - 0.3*1 = 0.295; c = 0.7*0.5 - 0 = 0.35, so c comes first.
    got = mmr_select(cands, vectors, channel_of, 3, 2, 0.7)
    assert [s.video_id for s in got] == [vid("a"), vid("c"), vid("b")]
    plain = mmr_select(cands, vectors, channel_of, 3, 2, 1.0)
    assert [s.video_id for s in plain] == [vid("a"), vid("b"), vid("c")]


def test_mmr_respects_channel_cap_and_limit() -> None:
    cands = [sv(f"v{i}", 1.0 - i / 100) for i in range(6)]
    vectors = {c.video_id: {f"t{i}": 1.0} for i, c in enumerate(cands)}
    channel_of = {c.video_id: ("A" if i < 4 else "B") for i, c in enumerate(cands)}
    got = mmr_select(cands, vectors, channel_of, 10, 2, 0.7)
    chans = [channel_of[s.video_id] for s in got]
    assert chans.count("A") == 2 and chans.count("B") == 2
    assert len(mmr_select(cands, vectors, channel_of, 1, 2, 0.7)) == 1


def test_mmr_ties_by_video_id() -> None:
    cands = [sv("b", 0.5), sv("a", 0.5)]
    vectors = {vid("a"): {"x": 1.0}, vid("b"): {"y": 1.0}}
    got = mmr_select(cands, vectors, {vid("a"): "A", vid("b"): "B"}, 2, 2, 0.7)
    assert [s.video_id for s in got] == [vid("a"), vid("b")]
