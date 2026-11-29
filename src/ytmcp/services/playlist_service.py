"""Playlist service: proposal generation (B24) and confirmation with resume (B25)."""

import asyncio
import sqlite3
import uuid
from collections.abc import Callable, Sequence
from datetime import timedelta

from ytmcp.config import Settings
from ytmcp.domain.constraint_solver import format_hm, solve, window_seconds
from ytmcp.domain.cosine import cosine
from ytmcp.domain.difficulty import difficulty, order_playlist
from ytmcp.domain.tfidf import build_corpus, vectorise
from ytmcp.errors import (
    ApprovalPending,
    ChannelRequired,
    ProposalInvalid,
    QuotaExhausted,
    UpstreamError,
    YtmcpError,
)
from ytmcp.infra.audit_log import AuditLog
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import Clock
from ytmcp.infra.db import transaction
from ytmcp.models import (
    Candidate,
    ConfirmResult,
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
from ytmcp.services.confirmation_gate import (
    ApprovalContext,
    ConfirmationGate,
    items_hash,
    load_proposal,
    playlist_title,
)
from ytmcp.services.quota_guard import QuotaGuard

SEARCH_MAX_RESULTS = 50
PLAYLIST_URL = "https://www.youtube.com/playlist?list={}"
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
        *,
        gate: ConfirmationGate | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._provider = provider
        self._guard = guard
        self._conn = conn
        self._clock = clock
        self._settings = settings
        self._cache = cache
        self._uuid = uuid_factory
        self._languages: dict[str, str | None] = {}
        self._gate = gate
        self._audit = audit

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

    # -- confirm and resume (B25) ------------------------------------------------

    def _set_state(self, proposal_id: str, state: ProposalState) -> None:
        self._conn.execute(
            "UPDATE playlist_proposal SET state = ? WHERE proposal_id = ?",
            (state.value, proposal_id),
        )

    def _audit_write(self, event: str, proposal_id: str) -> None:
        if self._audit is not None:
            self._audit.write(event, proposal_id, "user_confirm")

    def _mark_added(self, proposal_id: str, positions: Sequence[int]) -> None:
        self._conn.executemany(
            "UPDATE proposal_item SET added_ok = 1 WHERE proposal_id = ? AND pos = ?",
            [(proposal_id, pos) for pos in positions],
        )

    def _added_count(self, proposal_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM proposal_item WHERE proposal_id = ? AND added_ok = 1",
            (proposal_id,),
        ).fetchone()
        return int(row[0])

    def _fail(self, proposal_id: str, err: BaseException) -> None:
        if isinstance(err, QuotaExhausted):
            self._guard.mark_exhausted()
        self._set_state(proposal_id, ProposalState.FAILED)
        self._audit_write("fail", proposal_id)

    def _load_confirmable(self, proposal_id: str) -> Proposal:
        if self._gate is None:
            raise UpstreamError("No approval gate is configured.")
        proposal = load_proposal(self._conn, proposal_id)
        if proposal is None:
            raise ProposalInvalid("The proposal is unknown.")
        if proposal.state not in (ProposalState.PROPOSED, ProposalState.PARTIALLY_CREATED):
            raise ProposalInvalid("The proposal is not awaiting confirmation.")
        return proposal

    async def _present_items(self, proposal: Proposal) -> set[str]:
        """Resume only: list the playlist (1 unit) so lost responses cannot cause duplicates."""
        if proposal.playlist_id is None:
            raise ProposalInvalid("The proposal has no playlist to resume.")
        self._guard.check([PlanItem(endpoint="playlist_items_list", count=1)], proposal.proposal_id)
        listed = await asyncio.to_thread(self._provider.list_playlist_items, proposal.playlist_id)
        present = {item.video_id for item in listed}
        self._mark_added(
            proposal.proposal_id, [i.position for i in proposal.items if i.video_id in present]
        )
        return present

    async def _approve(self, proposal: Proposal, ctx: ApprovalContext, resume: bool) -> None:
        assert self._gate is not None
        outcome = await self._gate.request_approval(proposal, ctx)
        if outcome == "pending":
            raise ApprovalPending()
        if outcome != "granted":
            if not resume:
                self._set_state(proposal.proposal_id, ProposalState.REJECTED)
            raise ProposalInvalid("The proposal was declined by the user.")
        self._gate.verify_and_consume(proposal.proposal_id, resume=resume)

    async def _create_playlist(self, proposal: Proposal) -> str:
        """Channel check and playlist insert; any failure here gives FAILED."""
        try:
            if await asyncio.to_thread(self._provider.my_channel) is None:
                raise ChannelRequired()
            playlist_id = await asyncio.to_thread(
                self._provider.create_playlist,
                playlist_title(proposal.request),
                "",
                proposal.request.visibility,
            )
        except Exception as err:
            self._fail(proposal.proposal_id, err)
            raise
        self._conn.execute(
            "UPDATE playlist_proposal SET playlist_id = ? WHERE proposal_id = ?",
            (playlist_id, proposal.proposal_id),
        )
        return playlist_id

    async def confirm(self, proposal_id: str, ctx: ApprovalContext) -> ConfirmResult:
        """Create the approved playlist, or resume a partial one (build contract section 10).

        The only caller of create_playlist and add_playlist_item. Blocking provider calls
        run in a worker thread because the human approval is awaited.
        """
        proposal = self._load_confirmable(proposal_id)
        resume = proposal.state is ProposalState.PARTIALLY_CREATED
        present = await self._present_items(proposal) if resume else set()
        await self._approve(proposal, ctx, resume)

        missing = [i for i in proposal.items if i.video_id not in present]
        inserts = PlanItem(endpoint="playlist_items_insert", count=len(missing))
        if resume:
            plan = [inserts]
        else:
            plan = [
                PlanItem(endpoint="channels_list", count=1),
                PlanItem(endpoint="playlists_insert", count=1),
                inserts,
            ]
        self._guard.check(plan, proposal_id)
        self._set_state(proposal_id, ProposalState.CONFIRMED)

        if resume:
            assert proposal.playlist_id is not None
            playlist_id = proposal.playlist_id
        else:
            playlist_id = await self._create_playlist(proposal)
        return await self._add_items(proposal_id, playlist_id, missing, len(proposal.items))

    async def _add_items(
        self, proposal_id: str, playlist_id: str, missing: list[ProposalItem], total: int
    ) -> ConfirmResult:
        url = PLAYLIST_URL.format(playlist_id)
        for item in missing:
            try:
                await asyncio.to_thread(
                    self._provider.add_playlist_item, playlist_id, item.video_id
                )
            except Exception as err:
                if isinstance(err, QuotaExhausted):
                    self._guard.mark_exhausted()
                self._set_state(proposal_id, ProposalState.PARTIALLY_CREATED)
                self._audit_write("fail", proposal_id)
                added = self._added_count(proposal_id)
                message = err.message if isinstance(err, YtmcpError) else "The request failed."
                return ConfirmResult(
                    state=ProposalState.PARTIALLY_CREATED,
                    playlist_id=playlist_id,
                    playlist_url=url,
                    items_added=added,
                    items_missing=total - added,
                    notices=[
                        f"{message} {added} of {total} videos were added; "
                        "call confirm_playlist again to resume."
                    ],
                )
            self._mark_added(proposal_id, [item.position])
        self._set_state(proposal_id, ProposalState.CREATED)
        self._audit_write("create", proposal_id)
        return ConfirmResult(
            state=ProposalState.CREATED,
            playlist_id=playlist_id,
            playlist_url=url,
            items_added=self._added_count(proposal_id),
            items_missing=0,
        )


__all__ = ["PLAYLIST_URL", "PlaylistService", "format_hm", "mmss"]
