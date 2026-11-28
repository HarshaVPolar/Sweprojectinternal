import math
from collections.abc import Sequence
from dataclasses import dataclass

from ytmcp.domain.tokenizer import tokenize
from ytmcp.models import TextDoc


@dataclass(frozen=True)
class Corpus:
    n_docs: int
    df: dict[str, int]
    idf: dict[str, float]
    title_weight: int
    tags_weight: int
    description_weight: int


def _validate_weight(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, not {type(value).__name__}")
    if value < 1:
        raise ValueError(f"{name} must be >= 1, got {value}")


def _extract_doc_terms(doc: TextDoc) -> set[str]:
    terms = set(tokenize(doc.title))
    for tag in doc.tags:
        terms.update(tokenize(tag))
    terms.update(tokenize(doc.description))
    return terms


def build_corpus(
    docs: Sequence[TextDoc],
    *,
    title_weight: int = 3,
    tags_weight: int = 2,
    description_weight: int = 1,
) -> Corpus:
    _validate_weight("title_weight", title_weight)
    _validate_weight("tags_weight", tags_weight)
    _validate_weight("description_weight", description_weight)

    n_docs = len(docs)
    if n_docs == 0:
        return Corpus(
            n_docs=0,
            df={},
            idf={},
            title_weight=title_weight,
            tags_weight=tags_weight,
            description_weight=description_weight,
        )

    df: dict[str, int] = {}
    for doc in docs:
        for term in _extract_doc_terms(doc):
            df[term] = df.get(term, 0) + 1

    idf: dict[str, float] = {}
    for term, term_df in df.items():
        idf[term] = math.log((1 + n_docs) / (1 + term_df)) + 1

    return Corpus(
        n_docs=n_docs,
        df=df,
        idf=idf,
        title_weight=title_weight,
        tags_weight=tags_weight,
        description_weight=description_weight,
    )


def _accumulate_weighted_counts(doc: TextDoc, corpus: Corpus) -> dict[str, float]:
    counts: dict[str, float] = {}
    for token in tokenize(doc.title):
        counts[token] = counts.get(token, 0.0) + corpus.title_weight
    for tag in doc.tags:
        for token in tokenize(tag):
            counts[token] = counts.get(token, 0.0) + corpus.tags_weight
    for token in tokenize(doc.description):
        counts[token] = counts.get(token, 0.0) + corpus.description_weight
    return counts


def vectorise(doc: TextDoc, corpus: Corpus) -> dict[str, float]:
    counts = _accumulate_weighted_counts(doc, corpus)
    total = sum(counts.values())
    if total == 0.0:
        return {}

    n_docs = corpus.n_docs
    unseen_idf = math.log((1 + n_docs) / 1) + 1

    raw_weights: dict[str, float] = {}
    for term, count in counts.items():
        tf = count / total
        term_idf = corpus.idf.get(term, unseen_idf)
        raw_weights[term] = tf * term_idf

    norm = math.sqrt(sum(w * w for w in raw_weights.values()))
    if norm == 0.0:
        return {}

    return {term: w / norm for term, w in raw_weights.items()}
