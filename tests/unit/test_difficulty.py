from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from ytmcp.domain.difficulty import difficulty, order_playlist
from ytmcp.models import Candidate, Video

pytestmark = pytest.mark.unit


def v(
    title: str,
    tags: Sequence[str] = (),
    duration: int | None = None,
) -> Video:
    return Video(
        id="vid00000001",
        title=title,
        channel_id="UC" + "a" * 22,
        published_at=datetime(2024, 1, 1, tzinfo=UTC),
        duration_s=duration,
        tags=list(tags),
    )


def test_scoring_examples() -> None:
    max_item_s = 1200
    v1 = v("Introduction to linear algebra", duration=600)
    assert difficulty(v1, max_item_s) == pytest.approx(0.3)

    v2 = v("Advanced proofs in algebra", duration=1200)
    assert difficulty(v2, max_item_s) == pytest.approx(1.0)

    v3 = v("Linear algebra lecture", duration=900)
    assert difficulty(v3, max_item_s) == pytest.approx(0.65)


@pytest.mark.parametrize(
    "kw",
    [
        "intro",
        "introduction",
        "basics",
        "beginner",
        "overview",
        "101",
        "crash course",
    ],
)
def test_beginner_keywords(kw: str) -> None:
    max_item_s = 1200
    title_lower = f"My {kw} video"
    v_lower = v(title_lower, duration=None)
    assert difficulty(v_lower, max_item_s) == pytest.approx(0.0)

    title_upper = title_lower.upper()
    v_upper = v(title_upper, duration=None)
    assert difficulty(v_upper, max_item_s) == pytest.approx(0.0)


@pytest.mark.parametrize(
    "kw",
    [
        "advanced",
        "deep dive",
        "proof",
        "theory",
        "masterclass",
        "graduate",
    ],
)
def test_advanced_keywords(kw: str) -> None:
    max_item_s = 1200
    title = f"My {kw} video"
    v_adv = v(title, duration=None)
    assert difficulty(v_adv, max_item_s) == pytest.approx(0.4)


def test_neutral() -> None:
    v_neutral = v("Linear algebra lecture", duration=None)
    assert difficulty(v_neutral, 1200) == pytest.approx(0.2)


def test_tags() -> None:
    max_item_s = 1200
    v_beg = v("Linear algebra lecture", tags=["Beginner"], duration=None)
    assert difficulty(v_beg, max_item_s) == pytest.approx(0.0)

    v_adv = v("Linear algebra lecture", tags=["Deep Dive"], duration=None)
    assert difficulty(v_adv, max_item_s) == pytest.approx(0.4)

    v_split = v("Linear algebra lecture", tags=["crash", "course"], duration=None)
    assert difficulty(v_split, max_item_s) == pytest.approx(0.2)


@pytest.mark.parametrize(
    "title",
    [
        "Reintroduction to algebra",
        "Introductions",
        "Python basic",
        "Short proofs",
    ],
)
def test_whole_words(title: str) -> None:
    v_item = v(title, duration=None)
    assert difficulty(v_item, 1200) == pytest.approx(0.2)


def test_beginner_wins() -> None:
    v_item = v("Advanced basics", duration=None)
    assert difficulty(v_item, 1200) == pytest.approx(0.0)


def test_punctuation_and_unicode() -> None:
    v1 = v("Intro: Linear Algebra!", duration=None)
    assert difficulty(v1, 1200) == pytest.approx(0.0)

    v2 = v("Caf\u00e9 basics", duration=None)
    assert difficulty(v2, 1200) == pytest.approx(0.0)


def test_duration_part() -> None:
    max_item_s = 1200
    assert difficulty(v("Linear algebra lecture", duration=5000), max_item_s) == pytest.approx(0.8)
    assert difficulty(v("Linear algebra lecture", duration=1200), max_item_s) == pytest.approx(0.8)
    assert difficulty(v("Linear algebra lecture", duration=0), max_item_s) == pytest.approx(0.2)
    assert difficulty(v("Linear algebra lecture", duration=300), max_item_s) == pytest.approx(0.35)
    assert difficulty(v("Linear algebra lecture", duration=None), max_item_s) == pytest.approx(0.2)


def test_invalid_max() -> None:
    video_item = v("Linear algebra lecture")
    with pytest.raises(ValueError):
        difficulty(video_item, 0)
    with pytest.raises(ValueError):
        difficulty(video_item, -5)
    with pytest.raises(TypeError):
        difficulty(video_item, True)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        difficulty(video_item, False)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        difficulty(video_item, 1200.0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        difficulty(video_item, "1200")  # type: ignore[arg-type]


def test_ordering() -> None:
    cand_b = Candidate.model_construct(
        video_id="b",
        channel_id="UC" + "a" * 22,
        duration_s=100,
        relevance=0.5,
        difficulty=0.3,
    )
    cand_c = Candidate.model_construct(
        video_id="c",
        channel_id="UC" + "a" * 22,
        duration_s=100,
        relevance=0.9,
        difficulty=0.3,
    )
    cand_z = Candidate.model_construct(
        video_id="z",
        channel_id="UC" + "a" * 22,
        duration_s=100,
        relevance=0.1,
        difficulty=0.1,
    )
    cand_a = Candidate.model_construct(
        video_id="a",
        channel_id="UC" + "a" * 22,
        duration_s=100,
        relevance=0.9,
        difficulty=0.3,
    )

    items = [cand_b, cand_c, cand_z, cand_a]
    original_items = list(items)

    result = order_playlist(items)

    assert [c.video_id for c in result] == ["z", "a", "c", "b"]
    assert items == original_items
    assert result is not items
    assert order_playlist([]) == []
