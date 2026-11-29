"""Playlist service: proposal generation (B24). Confirmation follows in B25."""

import sqlite3
import uuid
from collections.abc import Callable, Sequence
from datetime import timedelta

from ytmcp.config import Settings
from ytmcp.domain.constraint_solver import format_hm, solve, window_seconds
from ytmcp.domain.cosine import cosine
from ytmcp.domain.difficulty import difficulty, order_playlist
from ytmcp.domain.tfidf import build_corpus, vectorise
from ytmcp.errors import ChannelRequired
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import Clock
from ytmcp.infra.db import transaction
from ytmcp.models import (
    Candidate,
    PlanItem,
    PlaylistRequest,
    Proposal,
    ProposalItem,
    ProposalState,
    SolveSpec,
    TextDoc,
    Video,
)
from ytmcp.providers.base import YouTubeProvider
from ytmcp.services.confirmation_gate import items_hash
from ytmcp.services.quota_guard import QuotaGuard

SEARCH_MAX_RESULTS = 50
TOPIC_DOC_ID = "__topic__"


def mmss(seconds: int) -> str:
    """Format seconds as m:ss (minutes are not capped at 59)."""
    return f"{seconds // 60}:{seconds % 60:02d}"


class PlaylistService:
    """Builds playlist proposals; the only future caller of the YouTube write methods."""

    def __init__(
        self,
        provider: YouTubeProvider,
        guard: QuotaGuard,
        conn: sqlite3.Connection,
        clock: Clock,
        settings: Settings,
        cache: Cache | None = None,
        uuid_factory: Callable[[], uuid.UUID] = uuid.uuid4,
    ) -> None:
        self._provider = provider
        self._guard = guard
        self._conn = conn
        self._clock = clock
        self._settings = settings
        self._cache = cache
        self._uuid = uuid_factory
        self._languages: dict[str, str | None] = {}

    # -- metadata -------------------------------------------------------------

    def _queries(self, req: PlaylistRequest) -> list[str]:
        queries = [req.topic, f"{req.topic} course lecture"]
        return queries[: self._settings.playlist.search_queries]

    def _fetch_videos(self, ids: Sequence[str]) -> list[Video]:
        found: dict[str, Video] = {}
        missing: list[str] = []
        for vid in ids:
            cached = self._cache.get(f"video:{vid}", "video") if self._cache else None
            if cached is not None:
                found[vid] = Video.model_validate(cached)
            else:
                missing.append(vid)
        if missing:
            for v in self._provider.get_videos(missing):
                found[v.id] = v
                if self._cache is not None:
                    self._cache.put(f"video:{v.id}", "video", v.model_dump(mode="json"))
        return [found[i] for i in ids if i in found]

    def _passes(self, v: Video, req: PlaylistRequest) -> bool:
        """Hard filters of scoring.md section 8."""
        return (
            v.duration_s is not None
            and self._settings.playlist.min_item_s <= v.duration_s <= req.max_video_duration_s
            and v.privacy == "public"
            and v.live_status == "none"
            and v.embeddable is not False
            and (v.language is None or v.language == req.language)
        )

    def _candidates(self, req: PlaylistRequest, videos: list[Video]) -> list[Candidate]:
        docs = [
            TextDoc(id=v.id, title=v.title, tags=v.tags, description=v.description) for v in videos
        ]
        topic = TextDoc(id=TOPIC_DOC_ID, title=req.topic)
        corpus = build_corpus([*docs, topic])
        topic_vec = vectorise(topic, corpus)
        return [
            Candidate(
                video_id=v.id,
                channel_id=v.channel_id,
                duration_s=v.duration_s or 0,
                relevance=cosine(topic_vec, vectorise(doc, corpus)),
                difficulty=difficulty(v, req.max_video_duration_s),
            )
            for v, doc in zip(videos, docs, strict=True)
        ]

    # -- propose ----------------------------------------------------------------

    def propose(self, req: PlaylistRequest) -> Proposal:
        """Search, filter, solve and store a proposal in state PROPOSED (no YouTube write)."""
        cfg = self._settings.playlist
        proposal_id = str(self._uuid())
        queries = self._queries(req)
        plan = [
            PlanItem(endpoint="search_list", count=len(queries)),
            PlanItem(endpoint="videos_list", count=2),
            PlanItem(endpoint="channels_list", count=1),
        ]
        self._guard.check(plan, proposal_id)

        ids: list[str] = []
        for q in queries:
            ids.extend(self._provider.search(q, type="video", max_results=SEARCH_MAX_RESULTS))
        videos = self._fetch_videos(list(dict.fromkeys(ids)))

        if self._provider.my_channel() is None:
            raise ChannelRequired()

        eligible = [v for v in videos if self._passes(v, req)]
        by_id = {v.id: v for v in eligible}
        spec = SolveSpec(
            target_s=req.total_duration_s,
            tolerance_pct=req.tolerance_pct,
            max_item_s=req.max_video_duration_s,
            per_channel_cap=cfg.per_channel_cap,
            dp_unit_s=cfg.dp_unit_s,
            dp_top_n=cfg.dp_top_n,
        )
        result = solve(self._candidates(req, eligible), spec)
        ordered = order_playlist(list(result.items))
        items = [
            ProposalItem(
                position=pos,
                video_id=c.video_id,
                title=by_id[c.video_id].title,
                channel_id=c.channel_id,
                channel_title=by_id[c.video_id].channel_title,
                duration_s=c.duration_s,
                score=c.relevance,
            )
            for pos, c in enumerate(ordered, start=1)
        ]
        for item in items:
            self._languages[item.video_id] = by_id[item.video_id].language

        now = self._clock.now()
        proposal = Proposal(
            proposal_id=proposal_id,
            request=req,
            items=items,
            total_s=result.total_s,
            feasible=result.feasible,
            shortfall_message=None if result.feasible else result.message,
            state=ProposalState.PROPOSED,
            items_hash=items_hash(req, [i.video_id for i in items]),
            expires_at=now + timedelta(minutes=cfg.proposal_ttl_min),
            estimated_cost=1 + 50 + 50 * len(items),
        )
        self._store(proposal, now.isoformat())
        return proposal

    def _store(self, p: Proposal, created_at: str) -> None:
        with transaction(self._conn) as conn:
            conn.execute(
                "INSERT INTO playlist_proposal (proposal_id, request_json, items_hash, total_s,"
                " feasible, state, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    p.proposal_id,
                    p.request.model_dump_json(),
                    p.items_hash,
                    p.total_s,
                    1 if p.feasible else 0,
                    p.state.value,
                    created_at,
                    p.expires_at.isoformat(),
                ),
            )
            conn.executemany(
                "INSERT INTO proposal_item (proposal_id, pos, video_id, score, duration_s)"
                " VALUES (?, ?, ?, ?, ?)",
                [(p.proposal_id, i.position, i.video_id, i.score, i.duration_s) for i in p.items],
            )

    # -- report -----------------------------------------------------------------

    def constraint_report(self, p: Proposal) -> list[str]:
        """One sentence per constraint saying whether it is met (UI-2)."""
        req = p.request
        cfg = self._settings.playlist
        lo, hi = window_seconds(req.total_duration_s, req.tolerance_pct)
        if p.feasible:
            total = f"met, total {format_hm(p.total_s)}"
        else:
            total = f"not met, {p.shortfall_message}"
        longest = max((i.duration_s for i in p.items), default=0)
        counts: dict[str, int] = {}
        for i in p.items:
            counts[i.channel_id] = counts.get(i.channel_id, 0) + 1
        unknown = sum(1 for i in p.items if self._languages.get(i.video_id) is None)
        return [
            f"Total duration {format_hm(req.total_duration_s)} (window {format_hm(lo)} to "
            f"{format_hm(hi)}): {total}.",
            f"Maximum video length {req.max_video_duration_s // 60} min: met, longest is "
            f"{mmss(longest)}.",
            f"Language {req.language}: met; {unknown} chosen videos have an unknown language "
            "and were kept.",
            f"At most {cfg.per_channel_cap} videos per channel: met, largest is "
            f"{max(counts.values(), default=0)}.",
            f"Visibility: {req.visibility}.",
        ]


__all__ = ["PlaylistService", "format_hm", "mmss"]
