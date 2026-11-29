"""Unit tests for the ranker (B23, FR-1.7 to FR-1.12, FR-2.6; scoring.md sections 3 to 5)."""

import random
from datetime import UTC, datetime, timedelta

import pytest

from ytmcp.domain.ranker import (
    channel_components,
    combine,
    rank_channels,
    rank_videos,
    upload_rate,
    video_components,
)
from ytmcp.models import Channel, ChannelProfile, Video

pytestmark = pytest.mark.unit

VIDEO_W = {"text": 0.50, "tag": 0.20, "category": 0.15, "duration": 0.10, "language": 0.05}
CHANNEL_W = {"text": 0.55, "topic": 0.20, "cadence": 0.15, "size": 0.10}
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def video(
    vid: str,
    title: str = "Linear algebra lecture",
    *,
    tags: list[str] | None = None,
    category: str | None = "27",
    duration: int | None = 600,
    language: str | None = "en",
    description: str = "Vectors and matrices.",
) -> Video:
    return Video(
        id=vid,
        title=title,
        description=description,
        tags=["algebra", "math"] if tags is None else tags,
        category_id=category,
        duration_s=duration,
        channel_id="UC" + "a" * 22,
        language=language,
        published_at=T0,
    )


def profile(
    cid: str,
    *,
    subscribers: int | None = 1000,
    topics: list[str] | None = None,
    upload_days: list[int] | None = None,
    title: str = "Maths channel",
) -> ChannelProfile:
    days = [0, 10, 20] if upload_days is None else upload_days
    return ChannelProfile(
        channel=Channel(
            id=cid,
            title=title,
            description="Lectures on algebra.",
            keywords=["maths"],
            topic_ids=["/m/04rjg"] if topics is None else topics,
            subscriber_count=subscribers,
            published_at=T0,
        ),
        recent_titles=["Linear algebra lecture"],
        recent_tags=["algebra"],
        recent_published_at=[T0 + timedelta(days=d) for d in days],
    )


def cid(c: str) -> str:
    return "UC" + c * 22


# --- worked examples (scoring.md sections 4 and 5) ----------------------------------


def test_video_example_all_components() -> None:
    seed = video("seed0000001", tags=["a", "b", "c"], duration=600)
    cand = video("cand0000001", tags=["b", "c", "d"], duration=900)
    comps = video_components(seed, cand, text_cosine=0.6)
    assert comps["tag"] == pytest.approx(0.5)
    assert comps["category"] == 1.0
    assert comps["duration"] == pytest.approx(0.7075, abs=1e-4)
    assert comps["language"] == 1.0
    assert round(combine(comps, VIDEO_W), 4) == 0.6708


def test_video_example_missing_tags() -> None:
    seed = video("seed0000001", tags=["a", "b"], duration=600)
    cand = video("cand0000001", tags=[], duration=900)
    comps = video_components(seed, cand, text_cosine=0.6)
    assert comps["tag"] is None
    assert round(combine(comps, VIDEO_W), 4) == 0.7134


def test_channel_example_all_components() -> None:
    seed = profile(
        cid("S"),
        subscribers=1_000_000,
        topics=["a", "b", "c"],
        upload_days=[0, *range(10, 141, 10)],
    )  # 15 uploads over 140 days
    cand = profile(
        cid("C"),
        subscribers=100_000,
        topics=["b", "c", "d"],
        upload_days=[0, 5, 10, 15, 20, 25, 30],
    )  # 7 uploads over 30 days
    assert upload_rate(seed.recent_published_at) == pytest.approx(0.1)
    assert upload_rate(cand.recent_published_at) == pytest.approx(0.2)
    comps = channel_components(seed, cand, text_cosine=0.4)
    assert comps["topic"] == pytest.approx(0.5)
    assert comps["cadence"] == pytest.approx(0.5)
    assert comps["size"] == pytest.approx(0.5)
    assert round(combine(comps, CHANNEL_W), 4) == 0.445


def test_channel_example_hidden_subscribers() -> None:
    seed = profile(
        cid("S"),
        subscribers=1_000_000,
        topics=["a", "b", "c"],
        upload_days=[0, *range(10, 141, 10)],
    )
    cand = profile(
        cid("C"), subscribers=None, topics=["b", "c", "d"], upload_days=[0, 5, 10, 15, 20, 25, 30]
    )
    comps = channel_components(seed, cand, text_cosine=0.4)
    assert comps["size"] is None
    assert round(combine(comps, CHANNEL_W), 4) == 0.4389


# --- combine and component rules ------------------------------------------------------


def test_weights_not_summing_to_one_are_renormalised_over_defined() -> None:
    w = {"text": 1.0, "tag": 1.0, "category": 2.0, "duration": 0.0, "language": 0.0}
    comps = {"text": 0.5, "tag": None, "category": 1.0, "duration": 0.2, "language": 1.0}
    # defined weights: text 1 + category 2 + duration 0 + language 0 = 3
    assert combine(comps, w) == pytest.approx((0.5 * 1 + 1.0 * 2) / 3)


def test_combine_with_nothing_defined_is_zero() -> None:
    assert combine({"text": None, "tag": None}, {"text": 0.5, "tag": 0.5}) == 0.0


def test_only_text_defined() -> None:
    seed = video("seed0000001", tags=[], category=None, duration=None, language=None)
    cand = video("cand0000001", tags=[], category=None, duration=None, language=None)
    comps = video_components(seed, cand, text_cosine=0.42)
    assert comps == {
        "text": 0.42,
        "tag": None,
        "category": None,
        "duration": None,
        "language": None,
    }
    assert combine(comps, VIDEO_W) == pytest.approx(0.42)


def test_category_and_language_mismatch_are_zero() -> None:
    seed = video("seed0000001", category="27", language="en")
    cand = video("cand0000001", category="10", language="fr")
    comps = video_components(seed, cand, text_cosine=0.5)
    assert comps["category"] == 0.0
    assert comps["language"] == 0.0


def test_tags_compared_lower_cased_and_trimmed() -> None:
    seed = video("seed0000001", tags=["Linear Algebra", " Matrices "])
    cand = video("cand0000001", tags=["linear algebra", "matrices"])
    assert video_components(seed, cand, text_cosine=0.5)["tag"] == 1.0


def test_cadence_undefined_with_fewer_than_two_uploads() -> None:
    assert upload_rate([]) is None
    assert upload_rate([T0]) is None
    seed = profile(cid("S"), upload_days=[0])
    cand = profile(cid("C"))
    assert channel_components(seed, cand, text_cosine=0.3)["cadence"] is None


def test_upload_rate_span_at_least_one_day() -> None:
    same_day = [T0, T0 + timedelta(hours=2), T0 + timedelta(hours=5)]
    assert upload_rate(same_day) == pytest.approx(2.0)


# --- rank_videos ----------------------------------------------------------------------


def _cands() -> list[Video]:
    return [
        video("vidaaaaaaa1", "Linear algebra lecture one"),
        video("vidaaaaaaa2", "Linear algebra lecture one"),  # identical: tie with ...1
        video("vidbbbbbbbb", "Cooking pasta at home", tags=["food"], category="26"),
        video("vidccccccc1", "Matrices and linear maps", tags=["algebra"]),
        video("vidddddddd1", "Gardening tips", tags=[], language=None),
    ]


def test_rank_videos_sorted_tie_broken_by_id_and_seed_excluded() -> None:
    seed = video("seed0000001", "Linear algebra lecture one")
    ranked = rank_videos(seed, [seed, *_cands()], VIDEO_W, limit=10)
    ids = [r.video_id for r in ranked]
    assert "seed0000001" not in ids
    scores = [r.score for r in ranked]
    assert scores == sorted(scores, reverse=True)
    assert ids.index("vidaaaaaaa1") < ids.index("vidaaaaaaa2")
    assert ranked[0].score == pytest.approx(ranked[1].score)
    assert ids[-1] in {"vidbbbbbbbb", "vidddddddd1"}


def test_rank_videos_shuffle_gives_same_order() -> None:
    seed = video("seed0000001", "Linear algebra lecture one")
    base = [r.video_id for r in rank_videos(seed, _cands(), VIDEO_W, limit=10)]
    rng = random.Random(7)
    for _ in range(5):
        cands = _cands()
        rng.shuffle(cands)
        assert [r.video_id for r in rank_videos(seed, cands, VIDEO_W, limit=10)] == base


def test_rank_videos_limit_and_components() -> None:
    seed = video("seed0000001", "Linear algebra lecture one")
    ranked = rank_videos(seed, _cands(), VIDEO_W, limit=2)
    assert len(ranked) == 2
    assert set(ranked[0].components) == set(VIDEO_W)
    assert 0.0 <= ranked[0].components["text"] <= 1.0  # type: ignore[operator]


def test_rank_videos_candidate_without_tags_has_note() -> None:
    seed = video("seed0000001", "Linear algebra lecture one")
    [scored] = rank_videos(seed, [video("vidnotags01", tags=[])], VIDEO_W, limit=5)
    assert scored.components["tag"] is None
    assert any("tag" in note for note in scored.notes)


def test_rank_videos_field_weights_change_text_score() -> None:
    seed = video("seed0000001", "Linear algebra", description="cooking")
    cand = video("cand0000001", "Gardening", description="cooking")
    title_heavy = rank_videos(seed, [cand], VIDEO_W, limit=1, field_weights=(3, 2, 1))
    desc_heavy = rank_videos(seed, [cand], VIDEO_W, limit=1, field_weights=(1, 1, 5))
    assert desc_heavy[0].components["text"] > title_heavy[0].components["text"]  # type: ignore[operator]


def test_rank_videos_empty() -> None:
    seed = video("seed0000001")
    assert rank_videos(seed, [], VIDEO_W, limit=10) == []
    assert rank_videos(seed, [seed], VIDEO_W, limit=10) == []


# --- rank_channels --------------------------------------------------------------------


def test_rank_channels_seed_excluded_sorted_and_deterministic() -> None:
    seed = profile(cid("S"))
    cands = [
        profile(cid("B"), title="Maths channel"),
        profile(cid("A"), title="Maths channel"),
        profile(cid("C"), title="Cooking", topics=["/m/food"], subscribers=5),
        profile(cid("D"), subscribers=None, upload_days=[3]),
    ]
    ranked = rank_channels(seed, [seed, *cands], CHANNEL_W, limit=10)
    ids = [r.channel_id for r in ranked]
    assert cid("S") not in ids
    assert ids.index(cid("A")) < ids.index(cid("B"))
    assert [r.score for r in ranked] == sorted((r.score for r in ranked), reverse=True)
    shuffled = list(reversed(cands))
    assert [r.channel_id for r in rank_channels(seed, shuffled, CHANNEL_W, limit=10)] == ids
    hidden = next(r for r in ranked if r.channel_id == cid("D"))
    assert hidden.components["size"] is None and hidden.components["cadence"] is None
    assert any("size" in n for n in hidden.notes)
    assert len(rank_channels(seed, cands, CHANNEL_W, limit=2)) == 2
