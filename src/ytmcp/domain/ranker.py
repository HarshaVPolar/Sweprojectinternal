"""Video and channel ranking (B23, scoring.md sections 3 to 5). Pure: no I/O, clock or RNG."""

from collections.abc import Mapping, Sequence
from datetime import datetime

from ytmcp.domain.cosine import cosine, jaccard, proximity
from ytmcp.domain.tfidf import build_corpus, vectorise
from ytmcp.models import ChannelProfile, ScoredChannel, ScoredVideo, TextDoc, Video

# Formula constants of scoring.md sections 4 and 5 (not tunable weights).
DURATION_FACTOR = 4.0
CADENCE_FACTOR = 4.0
SIZE_FACTOR = 100.0
SECONDS_PER_DAY = 86400.0

Components = dict[str, float | None]
FieldWeights = tuple[int, int, int]


def combine(components: Mapping[str, float | None], w: Mapping[str, float]) -> float:
    """Weighted sum over the defined components, divided by the sum of their weights."""
    num = 0.0
    den = 0.0
    for key, value in components.items():
        if value is None:
            continue
        weight = w.get(key, 0.0)
        num += weight * value
        den += weight
    return num / den if den > 0.0 else 0.0


def _equal(a: str | None, b: str | None) -> float | None:
    if a is None or b is None:
        return None
    return 1.0 if a == b else 0.0


def _tag_set(tags: Sequence[str]) -> set[str]:
    return {t.strip().lower() for t in tags if t.strip()}


def video_components(seed: Video, cand: Video, text_cosine: float) -> Components:
    """Components of the video score; tags are undefined when either side has none."""
    seed_tags, cand_tags = _tag_set(seed.tags), _tag_set(cand.tags)
    tag = jaccard(seed_tags, cand_tags) if seed_tags and cand_tags else None
    duration = None
    if seed.duration_s is not None and cand.duration_s is not None:
        duration = proximity(seed.duration_s, cand.duration_s, DURATION_FACTOR)
    return {
        "text": text_cosine,
        "tag": tag,
        "category": _equal(seed.category_id, cand.category_id),
        "duration": duration,
        "language": _equal(seed.language, cand.language),
    }


def upload_rate(dates: Sequence[datetime]) -> float | None:
    """Uploads per day: (count - 1) / max(span in days, 1); undefined below 2 dates."""
    if len(dates) < 2:
        return None
    ordered = sorted(dates)
    span_days = (ordered[-1] - ordered[0]).total_seconds() / SECONDS_PER_DAY
    return (len(ordered) - 1) / max(span_days, 1.0)


def channel_components(
    seed: ChannelProfile, cand: ChannelProfile, text_cosine: float
) -> Components:
    """Components of the channel score; undefined cadence or size are None."""
    seed_rate = upload_rate(seed.recent_published_at)
    cand_rate = upload_rate(cand.recent_published_at)
    cadence = None
    if seed_rate is not None and cand_rate is not None:
        cadence = proximity(seed_rate, cand_rate, CADENCE_FACTOR)
    seed_subs = seed.channel.subscriber_count
    cand_subs = cand.channel.subscriber_count
    size = None
    if seed_subs is not None and cand_subs is not None:
        size = proximity(seed_subs, cand_subs, SIZE_FACTOR)
    return {
        "text": text_cosine,
        "topic": jaccard(set(seed.channel.topic_ids), set(cand.channel.topic_ids)),
        "cadence": cadence,
        "size": size,
    }


def _notes(components: Mapping[str, float | None]) -> list[str]:
    return [
        f"{key} undefined: dropped and weights renormalised"
        for key, value in components.items()
        if value is None
    ]


def _video_doc(v: Video) -> TextDoc:
    return TextDoc(id=v.id, title=v.title, tags=list(v.tags), description=v.description)


def _profile_doc(p: ChannelProfile) -> TextDoc:
    ch = p.channel
    return TextDoc(
        id=ch.id,
        title=ch.title,
        tags=[*ch.keywords, *p.recent_tags],
        description=" ".join([ch.description, *p.recent_titles]).strip(),
    )


def _text_cosines(seed: TextDoc, docs: Sequence[TextDoc], fw: FieldWeights) -> list[float]:
    corpus = build_corpus(
        [seed, *docs], title_weight=fw[0], tags_weight=fw[1], description_weight=fw[2]
    )
    seed_vec = vectorise(seed, corpus)
    return [cosine(seed_vec, vectorise(d, corpus)) for d in docs]


def rank_videos(
    seed: Video,
    cands: Sequence[Video],
    w: Mapping[str, float],
    limit: int,
    *,
    field_weights: FieldWeights = (3, 2, 1),
) -> list[ScoredVideo]:
    """Score candidates against the seed; score descending, then ID; seed never returned."""
    pool = [c for c in cands if c.id != seed.id]
    texts = _text_cosines(_video_doc(seed), [_video_doc(c) for c in pool], field_weights)
    scored = []
    for cand, text in zip(pool, texts, strict=True):
        comps = video_components(seed, cand, text)
        scored.append(
            ScoredVideo(
                video_id=cand.id, score=combine(comps, w), components=comps, notes=_notes(comps)
            )
        )
    scored.sort(key=lambda s: (-s.score, s.video_id))
    return scored[: max(limit, 0)]


def rank_channels(
    seed: ChannelProfile,
    cands: Sequence[ChannelProfile],
    w: Mapping[str, float],
    limit: int,
    *,
    field_weights: FieldWeights = (3, 2, 1),
) -> list[ScoredChannel]:
    """Score channel profiles against the seed; score descending, then ID; seed excluded."""
    pool = [c for c in cands if c.channel.id != seed.channel.id]
    texts = _text_cosines(_profile_doc(seed), [_profile_doc(c) for c in pool], field_weights)
    scored = []
    for cand, text in zip(pool, texts, strict=True):
        comps = channel_components(seed, cand, text)
        scored.append(
            ScoredChannel(
                channel_id=cand.channel.id,
                score=combine(comps, w),
                components=comps,
                notes=_notes(comps),
            )
        )
    scored.sort(key=lambda s: (-s.score, s.channel_id))
    return scored[: max(limit, 0)]


__all__ = [
    "channel_components",
    "combine",
    "rank_channels",
    "rank_videos",
    "upload_rate",
    "video_components",
]
