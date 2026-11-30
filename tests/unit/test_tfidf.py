import dataclasses
import math

import pytest

from ytmcp.domain.tfidf import Corpus, build_corpus, vectorise
from ytmcp.domain.tokenizer import STOP_WORDS, tokenize
from ytmcp.models import TextDoc

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Linear-Algebra: Vectors_and_Matrices 101!",
            ["linear", "algebra", "vectors", "matrices", "101"],
        ),
        (
            "Caf\u00e9 Z\u00fcrich \u65e5\u672c\u8a9e",
            ["caf\u00e9", "z\u00fcrich", "\u65e5\u672c\u8a9e"],
        ),
        ("\uff21\uff22\uff23\uff11\uff12\uff13", ["abc123"]),
        ("\ufb01ne", ["fine"]),
        ("The quick brown fox", ["quick", "brown", "fox"]),
        ("C++ and C#", ["c", "c"]),
        ("x y", ["x", "y"]),
        ("", []),
        ("   ", []),
        ("!!! --- ???", []),
    ],
)
def test_tokenize_cases(text: str, expected: list[str]) -> None:
    assert tokenize(text) == expected


def test_stop_words() -> None:
    expected_words = {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "so",
        "that",
        "the",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    }
    assert isinstance(STOP_WORDS, frozenset)
    assert len(STOP_WORDS) == 36
    assert STOP_WORDS == expected_words
    for word in expected_words:
        assert tokenize(word) == []
    assert tokenize("The THE the") == []


def test_worked_example() -> None:
    d1 = TextDoc(id="d1", title="linear algebra basics")
    d2 = TextDoc(id="d2", title="linear algebra vectors")
    d3 = TextDoc(id="d3", title="cooking pasta basics")

    corpus = build_corpus([d1, d2, d3])

    assert corpus.n_docs == 3
    assert corpus.idf["linear"] == pytest.approx(1.2877, abs=1e-4)
    assert corpus.idf["vectors"] == pytest.approx(1.6931, abs=1e-4)

    v1 = vectorise(d1, corpus)
    assert v1["linear"] == pytest.approx(0.5774, abs=1e-4)
    assert v1["algebra"] == pytest.approx(0.5774, abs=1e-4)
    assert v1["basics"] == pytest.approx(0.5774, abs=1e-4)

    v2 = vectorise(d2, corpus)
    assert v2["linear"] == pytest.approx(0.5179, abs=1e-4)
    assert v2["algebra"] == pytest.approx(0.5179, abs=1e-4)
    assert v2["vectors"] == pytest.approx(0.6809, abs=1e-4)

    v3 = vectorise(d3, corpus)
    assert v3["basics"] == pytest.approx(0.4736, abs=1e-4)
    assert v3["cooking"] == pytest.approx(0.6227, abs=1e-4)
    assert v3["pasta"] == pytest.approx(0.6227, abs=1e-4)


def test_field_weights() -> None:
    doc = TextDoc(
        id="doc1",
        title="alpha",
        tags=["beta"],
        description="gamma",
    )
    corpus_default = build_corpus([doc])
    v_def = vectorise(doc, corpus_default)

    assert v_def["alpha"] == pytest.approx(0.8018, abs=1e-4)
    assert v_def["beta"] == pytest.approx(0.5345, abs=1e-4)
    assert v_def["gamma"] == pytest.approx(0.2673, abs=1e-4)

    corpus_equal = build_corpus(
        [doc],
        title_weight=1,
        tags_weight=1,
        description_weight=1,
    )
    v_eq = vectorise(doc, corpus_equal)
    assert v_eq["alpha"] == pytest.approx(0.5774, abs=1e-4)
    assert v_eq["beta"] == pytest.approx(0.5774, abs=1e-4)
    assert v_eq["gamma"] == pytest.approx(0.5774, abs=1e-4)

    doc_phrase = TextDoc(
        id="doc2",
        title="alpha",
        tags=["deep dive"],
        description="",
    )
    corpus_phrase = build_corpus([doc_phrase])
    v_phrase = vectorise(doc_phrase, corpus_phrase)
    assert "deep" in v_phrase
    assert "dive" in v_phrase


def test_unit_length() -> None:
    d1 = TextDoc(id="d1", title="linear algebra basics")
    d2 = TextDoc(id="d2", title="linear algebra vectors")
    d3 = TextDoc(id="d3", title="cooking pasta basics")
    corpus = build_corpus([d1, d2, d3])

    for d in (d1, d2, d3):
        v = vectorise(d, corpus)
        norm_sq = sum(w * w for w in v.values())
        assert norm_sq == pytest.approx(1.0, abs=1e-9)

    doc = TextDoc(
        id="doc1",
        title="alpha",
        tags=["beta"],
        description="gamma",
    )
    corpus_single = build_corpus([doc])
    v_single = vectorise(doc, corpus_single)
    norm_sq_single = sum(w * w for w in v_single.values())
    assert norm_sq_single == pytest.approx(1.0, abs=1e-9)


def test_empty_document() -> None:
    d = TextDoc(id="empty", title="the")
    corpus = build_corpus([TextDoc(id="d1", title="linear algebra")])
    assert vectorise(d, corpus) == {}


def test_df_counts_once() -> None:
    d1 = TextDoc(id="d1", title="linear linear linear")
    d2 = TextDoc(id="d2", title="linear")
    corpus = build_corpus([d1, d2])
    assert corpus.df["linear"] == 2


def test_unseen_term() -> None:
    d1 = TextDoc(id="d1", title="linear algebra basics")
    d2 = TextDoc(id="d2", title="linear algebra vectors")
    d3 = TextDoc(id="d3", title="cooking pasta basics")
    corpus = build_corpus([d1, d2, d3])

    unseen_doc = TextDoc(id="unseen", title="quantum")
    v = vectorise(unseen_doc, corpus)
    assert "quantum" in v
    assert v["quantum"] == pytest.approx(1.0, abs=1e-4)


def test_invalid_weights() -> None:
    docs = [TextDoc(id="d1", title="hello")]
    with pytest.raises(ValueError):
        build_corpus(docs, title_weight=0)
    with pytest.raises(ValueError):
        build_corpus(docs, tags_weight=0)
    with pytest.raises(ValueError):
        build_corpus(docs, description_weight=-1)
    with pytest.raises(TypeError):
        build_corpus(docs, title_weight=True)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        build_corpus(docs, tags_weight=False)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        build_corpus(docs, description_weight="1")  # type: ignore[arg-type]


def test_empty_corpus() -> None:
    corpus = build_corpus([])
    assert corpus.n_docs == 0
    assert corpus.df == {}
    assert corpus.idf == {}

    doc = TextDoc(id="d1", title="linear algebra")
    v = vectorise(doc, corpus)
    assert "linear" in v
    assert "algebra" in v
    assert sum(w * w for w in v.values()) == pytest.approx(1.0, abs=1e-9)


def test_immutability() -> None:
    corpus = build_corpus([])
    assert isinstance(corpus, Corpus)
    with pytest.raises(dataclasses.FrozenInstanceError):
        corpus.n_docs = 5  # type: ignore[misc]


# --- H2 mutation testing: cases the mutants showed were untested -----------------------


def test_repeated_token_accumulates_its_weight() -> None:
    doc = TextDoc(id="d", title="matrix matrix", description="vector")
    v = vectorise(doc, build_corpus([doc]))
    # counts: matrix 3 + 3 = 6, vector 1; one document, so every idf is equal.
    assert v["matrix"] == pytest.approx(6 / 37**0.5)
    assert v["vector"] == pytest.approx(1 / 37**0.5)


def test_custom_weights_are_kept_for_a_non_empty_corpus() -> None:
    doc = TextDoc(id="d", title="linear", tags=["matrix"], description="vector")
    corpus = build_corpus([doc], title_weight=5, tags_weight=4, description_weight=2)
    assert (corpus.title_weight, corpus.tags_weight, corpus.description_weight) == (5, 4, 2)
    v = vectorise(doc, corpus)
    assert v["linear"] / v["vector"] == pytest.approx(5 / 2)
    assert v["matrix"] / v["vector"] == pytest.approx(4 / 2)


def test_single_token_of_weight_one_is_a_unit_vector() -> None:
    doc = TextDoc(id="d", description="pasta")
    assert vectorise(doc, build_corpus([doc])) == {"pasta": pytest.approx(1.0)}


def test_one_document_corpus_has_idf_one() -> None:
    corpus = build_corpus([TextDoc(id="d", title="linear algebra")])
    assert corpus.df == {"linear": 1, "algebra": 1}
    assert corpus.idf == {"linear": pytest.approx(1.0), "algebra": pytest.approx(1.0)}


def test_unseen_term_idf_against_a_seen_term() -> None:
    corpus = build_corpus(
        [
            TextDoc(id="d1", title="linear algebra basics"),
            TextDoc(id="d2", title="linear algebra vectors"),
            TextDoc(id="d3", title="cooking pasta basics"),
        ]
    )
    v = vectorise(TextDoc(id="q", title="linear quantum"), corpus)
    seen = math.log((1 + 3) / (1 + 2)) + 1  # "linear": df 2 of 3 documents
    unseen = math.log((1 + 3) / 1) + 1  # "quantum": not in the corpus
    norm = math.hypot(seen, unseen)
    assert v["linear"] == pytest.approx(seen / norm)
    assert v["quantum"] == pytest.approx(unseen / norm)
