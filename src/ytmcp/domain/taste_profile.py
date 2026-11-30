"""Taste profile and MMR selection (B28, docs/design/scoring.md section 7). Pure."""

from collections.abc import Mapping, Sequence
from datetime import datetime

from ytmcp.domain.cosine import cosine
from ytmcp.domain.tfidf import build_corpus, vectorise
from ytmcp.models import ScoredVideo, TasteProfile, TextDoc

Sources = Mapping[str, Sequence[tuple[TextDoc, datetime]]]


def _decay(at: datetime, now: datetime, half_life_days: int) -> float:
    age_days = max((now - at).total_seconds() / 86400.0, 0.0)
    return float(0.5 ** (age_days / half_life_days))


def _add(into: dict[str, float], vec: Mapping[str, float], factor: float) -> None:
    for term, w in vec.items():
        into[term] = into.get(term, 0.0) + factor * w


def build_taste_profile(
    sources: Sources,
    now: datetime,
    weights: Mapping[str, float],
    half_life_days: int,
    top_n: int = 20,
) -> TasteProfile:
    """Weighted, decayed centroid of the source TF-IDF vectors; all empty raises ValueError."""
    if not any(sources.values()):
        raise ValueError("all taste sources are empty")
    corpus = build_corpus([d for items in sources.values() for d, _ in items])

    centroid: dict[str, float] = {}
    weight_sum = 0.0
    for name, items in sources.items():
        if not items:
            continue
        v_s: dict[str, float] = {}
        decay_sum = 0.0
        for d, at in items:
            k = _decay(at, now, half_life_days)
            _add(v_s, vectorise(d, corpus), k)
            decay_sum += k
        w = weights.get(name, 0.0)
        _add(centroid, v_s, w / decay_sum)
        weight_sum += w

    if weight_sum > 0:
        centroid = {t: x / weight_sum for t, x in centroid.items()}
    norm = sum(x * x for x in centroid.values()) ** 0.5
    vector = {t: x / norm for t, x in centroid.items()} if norm > 0 else {}
    top = sorted(vector, key=lambda t: (-vector[t], t))[:top_n]
    counts = {name: len(items) for name, items in sources.items()}
    return TasteProfile(vector=vector, top_terms=top, source_counts=counts)


def mmr_select(
    candidates: Sequence[ScoredVideo],
    vectors: Mapping[str, Mapping[str, float]],
    channel_of: Mapping[str, str],
    limit: int,
    per_channel_cap: int,
    lam: float,
) -> list[ScoredVideo]:
    """Greedy MMR: lam x rel - (1 - lam) x max cosine to the selected; channel cap; ties by id."""
    pool = sorted(candidates, key=lambda c: c.video_id)
    selected: list[ScoredVideo] = []
    per_channel: dict[str, int] = {}
    while pool and len(selected) < limit:
        best: ScoredVideo | None = None
        best_val = 0.0
        for c in pool:
            if per_channel.get(channel_of.get(c.video_id, ""), 0) >= per_channel_cap:
                continue
            vec = vectors.get(c.video_id, {})
            redundancy = max(
                (cosine(vec, vectors.get(s.video_id, {})) for s in selected), default=0.0
            )
            val = lam * c.score - (1 - lam) * redundancy
            if best is None or val > best_val:
                best, best_val = c, val
        if best is None:
            break
        selected.append(best)
        pool.remove(best)
        ch = channel_of.get(best.video_id, "")
        per_channel[ch] = per_channel.get(ch, 0) + 1
    return selected
