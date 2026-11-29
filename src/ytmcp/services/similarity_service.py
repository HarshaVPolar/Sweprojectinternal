"""Similarity service: similar videos and video summaries (B26). Similar channels follow in B27."""

import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from ytmcp.config import Settings
from ytmcp.domain.input_validator import normalise_video_id
from ytmcp.domain.ranker import rank_videos
from ytmcp.domain.tfidf import build_corpus, vectorise
from ytmcp.errors import InvalidParameter, NotFoundOrPrivate
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import Clock
from ytmcp.models import PlanItem, ScoredVideo, TextDoc, Video
from ytmcp.providers.base import YouTubeProvider
from ytmcp.services.quota_guard import QuotaGuard

PAGE_SIZE = 50
QUERY_TERMS = 6
MIN_CHAPTERS = 3
NO_TAGS_NOTICE = "Seed has no tags: tags ignored, weights renormalised."
_CHAPTER_RE = re.compile(r"^\s*((?:\d{1,2}:)?\d{1,2}:\d{2})\s+(\S.*?)\s*$")


@dataclass(frozen=True)
class VideoFilters:
    """Local filters of find_similar_videos (applied after the search, never sent to it)."""

    max_duration_s: int | None = None
    language: str | None = None
    published_after: date | None = None
    exclude_channels: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class SimilarVideos:
    results: list[tuple[Video, ScoredVideo]]
    notices: list[str]


@dataclass(frozen=True)
class VideoSummary:
    video: Video
    chapters: list[tuple[int, str]]


def _timestamp_s(text: str) -> int:
    total = 0
    for part in text.split(":"):
        total = total * 60 + int(part)
    return total


def parse_chapters(description: str) -> list[tuple[int, str]]:
    """Chapters from lines '<m:ss or h:mm:ss> <title>'; at least 3, strictly ascending."""
    chapters: list[tuple[int, str]] = []
    for line in description.splitlines():
        m = _CHAPTER_RE.match(line)
        if m:
            chapters.append((_timestamp_s(m.group(1)), m.group(2)))
    starts = [start for start, _ in chapters]
    if len(chapters) < MIN_CHAPTERS or any(
        b <= a for a, b in zip(starts, starts[1:], strict=False)
    ):
        return []
    return chapters


def _batches(count: int) -> int:
    return math.ceil(count / PAGE_SIZE)


class SimilarityService:
    """Finds similar videos and summarises a video from its metadata."""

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

    # -- cache ------------------------------------------------------------------

    def _cached_video(self, vid: str) -> Video | None:
        data = self._cache.get(f"video:{vid}", "video")
        return Video.model_validate(data) if data is not None else None

    def _fetch(self, ids: Sequence[str]) -> dict[str, Video]:
        found: dict[str, Video] = {}
        missing: list[str] = []
        for vid in dict.fromkeys(ids):
            cached = self._cached_video(vid)
            if cached is not None:
                found[vid] = cached
            else:
                missing.append(vid)
        if missing:
            for v in self._provider.get_videos(missing):
                found[v.id] = v
                self._cache.put(f"video:{v.id}", "video", v.model_dump(mode="json"))
        return found

    def _search_key(self, q: str) -> str:
        return f"search:video:{self._settings.similarity.default_candidates}:{q}"

    def _cached_search(self, q: str) -> list[str] | None:
        data = self._cache.get(self._search_key(q), "search")
        return [str(i) for i in data["ids"]] if data is not None else None

    def _search(self, q: str) -> list[str]:
        cached = self._cached_search(q)
        if cached is not None:
            return cached
        n = self._settings.similarity.default_candidates
        ids = self._provider.search(q, type="video", max_results=n)
        self._cache.put(self._search_key(q), "search", {"ids": ids})
        return ids

    # -- helpers ------------------------------------------------------------------

    def _field_weights(self) -> tuple[int, int, int]:
        sim = self._settings.similarity
        return (sim.field_weight_title, sim.field_weight_tags, sim.field_weight_description)

    def _query(self, seed: Video) -> str:
        """The 6 highest-weighted terms of the seed vector, ties alphabetical (scoring.md 6)."""
        doc = TextDoc(id=seed.id, title=seed.title, tags=seed.tags, description=seed.description)
        fw = self._field_weights()
        corpus = build_corpus(
            [doc], title_weight=fw[0], tags_weight=fw[1], description_weight=fw[2]
        )
        vector = vectorise(doc, corpus)
        terms = sorted(vector, key=lambda t: (-vector[t], t))[:QUERY_TERMS]
        return " ".join(terms)

    def _plan(self, seed: Video | None) -> list[PlanItem]:
        sim = self._settings.similarity
        candidates = sim.default_candidates * sim.fr1_search_queries
        if seed is None:
            return [
                PlanItem(endpoint="videos_list", count=1),
                PlanItem(
                    endpoint="search_list", count=sim.fr1_search_queries * _batches(candidates)
                ),
                PlanItem(endpoint="videos_list", count=_batches(candidates)),
            ]
        ids = self._cached_search(self._query(seed))
        if ids is None:
            return [
                PlanItem(
                    endpoint="search_list", count=sim.fr1_search_queries * _batches(candidates)
                ),
                PlanItem(endpoint="videos_list", count=_batches(candidates)),
            ]
        uncached = [i for i in ids if i != seed.id and self._cached_video(i) is None]
        return [PlanItem(endpoint="videos_list", count=_batches(len(uncached)))]

    def _seed(self, vid: str) -> Video:
        seed = self._fetch([vid]).get(vid)
        if seed is None or seed.privacy == "private":
            raise NotFoundOrPrivate()
        return seed

    @staticmethod
    def _keep(v: Video, f: VideoFilters) -> bool:
        if v.privacy != "public" or v.live_status != "none":
            return False
        if f.max_duration_s is not None and (
            v.duration_s is None or v.duration_s > f.max_duration_s
        ):
            return False
        if f.language is not None and v.language not in (None, f.language):
            return False
        if f.published_after is not None and v.published_at.date() < f.published_after:
            return False
        return v.channel_id not in f.exclude_channels

    # -- public -------------------------------------------------------------------

    def similar_videos(
        self, video: str, limit: int, filters: VideoFilters | None = None
    ) -> SimilarVideos:
        """Rank the candidates of one search built from the seed (FR-1)."""
        vid = normalise_video_id(video)
        sim = self._settings.similarity
        if not 1 <= limit <= sim.max_limit:
            raise InvalidParameter(f"limit must be between 1 and {sim.max_limit}.")
        flt = filters or VideoFilters()

        self._guard.check(self._plan(self._cached_video(vid)), str(uuid.uuid4()))
        seed = self._seed(vid)
        ids = [i for i in self._search(self._query(seed)) if i != vid]
        fetched = self._fetch(ids)
        cands = [fetched[i] for i in ids if i in fetched and self._keep(fetched[i], flt)]

        ranked = rank_videos(
            seed, cands, sim.video.model_dump(), limit, field_weights=self._field_weights()
        )
        notices = [] if seed.tags else [NO_TAGS_NOTICE]
        return SimilarVideos(results=[(fetched[s.video_id], s) for s in ranked], notices=notices)

    def summarise(self, video: str) -> VideoSummary:
        """Metadata summary with chapters from description timestamps (1 unit when uncached)."""
        vid = normalise_video_id(video)
        uncached = self._cached_video(vid) is None
        self._guard.check(
            [PlanItem(endpoint="videos_list", count=1 if uncached else 0)], str(uuid.uuid4())
        )
        seed = self._seed(vid)
        return VideoSummary(video=seed, chapters=parse_chapters(seed.description))


__all__ = [
    "NO_TAGS_NOTICE",
    "SimilarVideos",
    "SimilarityService",
    "VideoFilters",
    "VideoSummary",
    "parse_chapters",
]
