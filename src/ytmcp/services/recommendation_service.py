"""Recommendations from the user's taste profile (B28, FR-3, BR-3)."""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from ytmcp.config import Settings
from ytmcp.domain.cosine import cosine
from ytmcp.domain.taste_profile import build_taste_profile, mmr_select
from ytmcp.domain.tfidf import build_corpus, vectorise
from ytmcp.errors import EmptyProfile, InvalidParameter
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import Clock
from ytmcp.models import PlanItem, ScoredVideo, TextDoc, Video
from ytmcp.providers.base import YouTubeProvider
from ytmcp.services.quota_guard import QuotaGuard

PAGE_SIZE = 50
QUERY_TERMS = 6
MAX_PLAYLISTS = 20
UPLOAD_CHANNELS = 5
UPLOADS_PER_CHANNEL = 15
MAX_BECAUSE = 3
MAX_LIMIT = 50
SOURCES = ("likes", "playlists", "subscriptions")


@dataclass(frozen=True)
class RecFilters:
    """Local filters of recommend_videos."""

    max_duration_s: int | None = None
    language: str | None = None
    topic: str | None = None
    exclude_channels: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Recommendation:
    video: Video
    score: float
    because: list[str]


@dataclass(frozen=True)
class Recommendations:
    results: list[Recommendation]
    notices: list[str]


def _pages(n: int) -> int:
    return math.ceil(n / PAGE_SIZE)


def _doc(v: Video) -> TextDoc:
    return TextDoc(id=v.id, title=v.title, tags=v.tags, description=v.description)


class RecommendationService:
    """Builds a taste profile from the user's library and recommends unseen videos."""

    def __init__(
        self,
        provider: YouTubeProvider,
        guard: QuotaGuard,
        cache: Cache,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self._provider = provider
        self._guard = guard
        self._cache = cache
        self._clock = clock
        self._settings = settings

    def _plan(self, sources: Sequence[str]) -> list[PlanItem]:
        cap = self._settings.taste.source_cap
        plan: list[PlanItem] = []
        if "likes" in sources:
            plan.append(PlanItem(endpoint="videos_list", count=_pages(cap)))
        if "playlists" in sources:
            plan += [
                PlanItem(endpoint="playlists_list", count=1),
                PlanItem(endpoint="playlist_items_list", count=MAX_PLAYLISTS),
                PlanItem(endpoint="videos_list", count=_pages(cap)),
            ]
        if "subscriptions" in sources:
            plan += [
                PlanItem(endpoint="subscriptions_list", count=_pages(cap)),
                PlanItem(endpoint="channels_list", count=1),
                PlanItem(endpoint="playlist_items_list", count=UPLOAD_CHANNELS),
            ]
        searched = 2 * PAGE_SIZE + UPLOAD_CHANNELS * UPLOADS_PER_CHANNEL
        plan += [
            PlanItem(endpoint="search_list", count=2),
            PlanItem(endpoint="videos_list", count=_pages(searched)),
        ]
        return plan

    def _read_sources(
        self, sources: Sequence[str]
    ) -> tuple[dict[str, list[tuple[TextDoc, datetime]]], set[str], list[str]]:
        cap = self._settings.taste.source_cap
        read: dict[str, list[tuple[TextDoc, datetime]]] = {s: [] for s in sources}
        seen: set[str] = set()
        subscribed: list[str] = []
        if "likes" in sources:
            for v in self._provider.list_liked(cap):
                read["likes"].append((_doc(v), v.published_at))
                seen.add(v.id)
        if "playlists" in sources:
            added: dict[str, datetime] = {}
            for pl in self._provider.list_playlists(cap)[:MAX_PLAYLISTS]:
                for item in self._provider.list_playlist_items(pl.id, cap):
                    if len(added) < cap:
                        added.setdefault(item.video_id, item.added_at)
            seen |= set(added)
            for v in self._provider.get_videos(list(added)):
                read["playlists"].append((_doc(v), added[v.id]))
        if "subscriptions" in sources:
            for s in self._provider.list_subscriptions(cap):
                read["subscriptions"].append(
                    (TextDoc(id=s.channel_id, title=s.channel_title), s.subscribed_at)
                )
                subscribed.append(s.channel_id)
        return read, seen, subscribed

    def _candidates(
        self, top_terms: list[str], topic: str | None, subscribed: list[str]
    ) -> list[str]:
        prefix = f"{topic} " if topic else ""
        ids: list[str] = []
        for chunk in (top_terms[:QUERY_TERMS], top_terms[QUERY_TERMS : 2 * QUERY_TERMS]):
            if chunk:
                q = prefix + " ".join(chunk)
                ids += self._provider.search(q, type="video", max_results=PAGE_SIZE)
        if subscribed:
            for ch in self._provider.get_channels(subscribed[:UPLOAD_CHANNELS]):
                ids += self._provider.recent_uploads(ch, UPLOADS_PER_CHANNEL)
        return list(dict.fromkeys(ids))

    @staticmethod
    def _keep(v: Video, f: RecFilters) -> bool:
        if v.privacy != "public" or v.live_status != "none":
            return False
        if f.max_duration_s is not None and (
            v.duration_s is None or v.duration_s > f.max_duration_s
        ):
            return False
        if f.language is not None and v.language not in (None, f.language):
            return False
        return v.channel_id not in f.exclude_channels

    def recommend(
        self, limit: int, sources: Sequence[str], filters: RecFilters | None
    ) -> Recommendations:
        """Recommend unseen videos close to the taste centroid, diversified by MMR (FR-3)."""
        if not 1 <= limit <= MAX_LIMIT:
            raise InvalidParameter(f"limit must be between 1 and {MAX_LIMIT}.")
        chosen = [s for s in SOURCES if s in sources]
        if not chosen:
            raise InvalidParameter("sources must name likes, playlists or subscriptions.")
        flt = filters or RecFilters()
        taste = self._settings.taste

        self._guard.check(self._plan(chosen), str(uuid.uuid4()))
        read, seen, subscribed = self._read_sources(chosen)
        weights = {
            "likes": taste.likes,
            "playlists": taste.playlists,
            "subscriptions": taste.subscriptions,
        }
        try:
            profile = build_taste_profile(read, self._clock.now(), weights, taste.half_life_days)
        except ValueError as err:
            raise EmptyProfile() from err

        ids = [
            i for i in self._candidates(profile.top_terms, flt.topic, subscribed) if i not in seen
        ]
        videos = [
            v for v in self._provider.get_videos(ids) if v.id not in seen and self._keep(v, flt)
        ]

        source_docs = [d for items in read.values() for d, _ in items]
        corpus = build_corpus(source_docs + [_doc(v) for v in videos])
        vectors = {v.id: vectorise(_doc(v), corpus) for v in videos}
        scored = [
            ScoredVideo(video_id=v.id, score=cosine(profile.vector, vectors[v.id])) for v in videos
        ]
        picked = mmr_select(
            scored,
            vectors,
            {v.id: v.channel_id for v in videos},
            limit,
            taste.per_channel_top10,
            taste.mmr_lambda,
        )

        by_id = {v.id: v for v in videos}
        source_vecs = [(d.title, vectorise(d, corpus)) for d in source_docs if d.title]
        results = [
            Recommendation(
                video=by_id[s.video_id],
                score=min(max(s.score, 0.0), 1.0),
                because=self._because(vectors[s.video_id], source_vecs),
            )
            for s in picked
        ]
        return Recommendations(results=results, notices=[])

    @staticmethod
    def _because(
        vec: dict[str, float], source_vecs: list[tuple[str, dict[str, float]]]
    ) -> list[str]:
        ranked = sorted(source_vecs, key=lambda tv: (-cosine(vec, tv[1]), tv[0]))
        titles = list(dict.fromkeys(t for t, _ in ranked))
        return titles[:MAX_BECAUSE]
