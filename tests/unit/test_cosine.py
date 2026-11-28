import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ytmcp.domain.cosine import cosine, jaccard, proximity
from ytmcp.domain.tfidf import build_corpus, vectorise
from ytmcp.models import TextDoc

pytestmark = pytest.mark.unit


def test_cosine_basic() -> None:
    assert cosine({"a": 1.0}, {"a": 1.0}) == 1.0
    assert cosine({"a": 1.0}, {"b": 1.0}) == 0.0
    assert cosine({}, {"a": 1.0}) == 0.0
    assert cosine({"a": 1.0}, {}) == 0.0
    assert cosine({}, {}) == 0.0

    m1 = {"a": 0.6, "b": 0.8}
    m2 = {"a": 0.8, "b": 0.6}
    assert cosine(m1, m2) == pytest.approx(0.96)
    assert cosine(m1, m2) == cosine(m2, m1)


def test_cosine_on_tfidf_example() -> None:
    d1 = TextDoc(id="d1", title="linear algebra basics")
    d2 = TextDoc(id="d2", title="linear algebra vectors")
    d3 = TextDoc(id="d3", title="cooking pasta basics")

    corpus = build_corpus([d1, d2, d3])
    v1 = vectorise(d1, corpus)
    v2 = vectorise(d2, corpus)
    v3 = vectorise(d3, corpus)

    assert cosine(v1, v2) == pytest.approx(0.5980, abs=1e-4)
    assert cosine(v1, v3) == pytest.approx(0.2735, abs=1e-4)


def test_cosine_clamped() -> None:
    doc = TextDoc(id="doc", title="linear algebra basics vectors")
    corpus = build_corpus([doc])
    v1 = vectorise(doc, corpus)
    v2 = vectorise(doc, corpus)
    cos_val = cosine(v1, v2)
    assert cos_val <= 1.0
    assert cos_val == pytest.approx(1.0, abs=1e-9)


def test_jaccard() -> None:
    assert jaccard({"a", "b", "c"}, {"b", "c", "d"}) == pytest.approx(0.5)
    assert jaccard({"a", "b"}, {"a", "b"}) == pytest.approx(1.0)
    assert jaccard({"a"}, {"b"}) == pytest.approx(0.0)
    assert jaccard(set(), {"a"}) == pytest.approx(0.0)
    assert jaccard({"a"}, set()) == pytest.approx(0.0)
    assert jaccard(set(), set()) is None


def test_proximity_values() -> None:
    assert proximity(600, 900, 4) == pytest.approx(0.7075, abs=1e-4)
    assert proximity(1_000_000, 100_000, 100) == pytest.approx(0.5)
    assert proximity(5, 5, 4) == pytest.approx(1.0)
    assert proximity(400, 100, 4) == pytest.approx(0.0)
    assert proximity(1000, 100, 4) == pytest.approx(0.0)
    assert proximity(100, 1000, 4) == pytest.approx(0.0)
    assert proximity(600, 900, 4) == proximity(900, 600, 4)


def test_proximity_undefined_and_invalid() -> None:
    assert proximity(0, 5, 4) is None
    assert proximity(5, 0, 4) is None
    assert proximity(-1, 5, 4) is None
    assert proximity(5, -1, 4) is None

    with pytest.raises(ValueError):
        proximity(5, 5, 1)
    with pytest.raises(ValueError):
        proximity(5, 5, 0.5)
    with pytest.raises(ValueError):
        proximity(5, 5, 0)

    # Factor validation must happen before validation of x and y
    with pytest.raises(ValueError):
        proximity(0, 5, 1)
    with pytest.raises(ValueError):
        proximity(-1, 0, 0.5)


def _normalize_dict(d: dict[str, float]) -> dict[str, float]:
    norm = math.sqrt(sum(v * v for v in d.values()))
    return {k: v / norm for k, v in d.items()}


@settings(max_examples=200, deadline=None)
@given(
    d1=st.dictionaries(
        st.sampled_from("abcdef"),
        st.floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
        min_size=1,
    ),
    d2=st.dictionaries(
        st.sampled_from("abcdef"),
        st.floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
        min_size=1,
    ),
)
def test_cosine_properties(d1: dict[str, float], d2: dict[str, float]) -> None:
    v1 = _normalize_dict(d1)
    v2 = _normalize_dict(d2)

    cos_12 = cosine(v1, v2)
    assert 0.0 <= cos_12 <= 1.0
    assert cos_12 == pytest.approx(cosine(v2, v1), abs=1e-9)
    assert cosine(v1, v1) == pytest.approx(1.0, abs=1e-9)


@settings(max_examples=200, deadline=None)
@given(
    x=st.floats(min_value=0.001, max_value=1e9, allow_nan=False, allow_infinity=False),
    y=st.floats(min_value=0.001, max_value=1e9, allow_nan=False, allow_infinity=False),
    factor=st.floats(min_value=1.01, max_value=1000.0, allow_nan=False, allow_infinity=False),
)
def test_proximity_properties(x: float, y: float, factor: float) -> None:
    prox = proximity(x, y, factor)
    assert prox is not None
    assert 0.0 <= prox <= 1.0
    assert prox == pytest.approx(proximity(y, x, factor), abs=1e-9)
