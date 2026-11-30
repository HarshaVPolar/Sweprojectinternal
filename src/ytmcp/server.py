"""Composition root and MCP server setup."""

import asyncio
import functools
import inspect
import logging
import os
import sqlite3
import threading
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP  # type: ignore[attr-defined]
except ImportError:
    from mcp.server.mcpserver import MCPServer as FastMCP  # type: ignore[no-redef]

import ytmcp.tools as tools_pkg
from ytmcp.config import Settings
from ytmcp.errors import RateLimited, YtmcpError
from ytmcp.infra.approval_server import LoopbackApprovalServer
from ytmcp.infra.audit_log import AuditLog
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import Clock, SystemClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.oauth import OAuthManager
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.infra.rate_limiter import RateLimiter
from ytmcp.infra.token_store import TokenStore
from ytmcp.logging_setup import RedactingFilter
from ytmcp.models import QuotaStatus
from ytmcp.providers.base import YouTubeProvider
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.providers.live import LiveTransport, LiveYouTubeProvider
from ytmcp.providers.recording import RecordingProvider
from ytmcp.resources import auth_status as auth_status_resource
from ytmcp.resources import proposal as proposal_resource
from ytmcp.resources import quota_status as quota_status_resource
from ytmcp.resources import video as video_resource
from ytmcp.services.confirmation_gate import (
    ConfirmationGate,
    load_or_create_secret,
    load_proposal,
)
from ytmcp.services.engagement_service import EngagementService
from ytmcp.services.playlist_service import PlaylistService
from ytmcp.services.quota_guard import QuotaGuard
from ytmcp.services.recommendation_service import RecommendationService
from ytmcp.services.similarity_service import SimilarityService
from ytmcp.tools import (
    ToolDeps,
    analyse_engagement,
    confirm_playlist,
    find_similar_channels,
    find_similar_videos,
    get_auth_status,
    get_quota_status,
    propose_playlist,
    recommend_videos,
    summarise_video,
)

DEFAULT_FIXTURE_DIR = (
    Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures" / "youtube"
)
DEFAULT_RAW_DIR = DEFAULT_FIXTURE_DIR.parent / "_raw"
LEDGER_REQUEST_ID = "server"
# The request id of the tool call in progress; live quota is recorded under it (UI-5).
CURRENT_REQUEST: ContextVar[str | None] = ContextVar("ytmcp_tool_request", default=None)
LOCK_POLL_S = 0.005  # how often an async handler retries the handler lock (issue #66)


def stub_quota_status(settings: Settings, clock: Clock) -> QuotaStatus:
    """Compute stub QuotaStatus from configuration and clock."""
    used_today = 0
    reserve = settings.quota.daily_budget * settings.quota.safety_reserve_pct // 100
    remaining = settings.quota.daily_budget - reserve - used_today
    machine_remaining = settings.quota.machine_daily_budget
    reset_at = clock.next_reset()
    exhausted = False
    return QuotaStatus(
        used_today=used_today,
        remaining=remaining,
        reserve=reserve,
        machine_remaining=machine_remaining,
        reset_at=reset_at,
        exhausted=exhausted,
    )


def create_provider(
    settings: Settings,
    fixture_dir: Path | None = None,
    *,
    api_key: str | None = None,
    quota_recorder: Callable[[str, int], None] | None = None,
    raw_dir: Path | None = None,
    credentials: Callable[[tuple[str, ...]], Any] | None = None,
) -> YouTubeProvider:
    """Create the YouTubeProvider selected by settings.provider.

    live and recording use the official API: public reads with api_key, user-scoped reads and
    writes with credentials (the OAuth manager's credentials(scopes)). Without either, a call is
    refused with AUTH_REQUIRED before any request. recording also writes raw responses to
    raw_dir (git-ignored tests/fixtures/_raw by default).
    """
    if settings.provider == "fixture":
        f_dir = fixture_dir if fixture_dir is not None else DEFAULT_FIXTURE_DIR
        return FixtureYouTubeProvider(f_dir)
    if settings.provider in ("live", "recording"):
        transport = LiveTransport.from_settings(
            settings, api_key=api_key, credentials=credentials, quota_recorder=quota_recorder
        )
        if settings.provider == "live":
            return LiveYouTubeProvider(transport)
        return RecordingProvider(transport, raw_dir if raw_dir is not None else DEFAULT_RAW_DIR)
    raise ValueError(f"Unknown provider '{settings.provider}'")


TOOL_REGISTRARS: tuple[Callable[[Any, ToolDeps], None], ...] = (
    get_quota_status.register,
    get_auth_status.register,
    propose_playlist.register,
    confirm_playlist.register,
    find_similar_videos.register,
    summarise_video.register,
    find_similar_channels.register,
    recommend_videos.register,
    analyse_engagement.register,
)


RESOURCE_REGISTRARS: tuple[Callable[[Any, ToolDeps], None], ...] = (
    quota_status_resource.register,
    video_resource.register,
    proposal_resource.register,
    auth_status_resource.register,
)


@dataclass(frozen=True)
class Runtime:
    """Shared infrastructure built once per server process."""

    settings: Settings
    clock: Clock
    conn: sqlite3.Connection
    cache: Cache
    ledger: QuotaLedger
    guard: QuotaGuard
    audit: AuditLog
    provider: YouTubeProvider
    oauth: Any
    limiter: RateLimiter


def build_runtime(
    settings: Settings,
    clock: Clock | None = None,
    provider: YouTubeProvider | None = None,
    oauth: Any = None,
) -> Runtime:
    """Open the database under settings.data_dir, migrate it and build the shared services."""
    clk = clock if clock is not None else SystemClock(reset_tz=settings.quota.reset_tz)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(settings.data_dir / "ytmcp.db")
    migrate(conn)
    ledger = QuotaLedger(conn, clk)
    auth = (
        oauth if oauth is not None else OAuthManager(TokenStore(conn, settings.data_dir, clk), clk)
    )
    return Runtime(
        settings=settings,
        clock=clk,
        conn=conn,
        cache=Cache(conn, clk, settings.cache),
        ledger=ledger,
        guard=QuotaGuard(settings.quota, ledger, clk),
        audit=AuditLog(conn, clk),
        provider=provider
        if provider is not None
        else create_provider(
            settings,
            api_key=os.environ.get("YT_API_KEY") or None,
            quota_recorder=lambda endpoint, units: ledger.record(
                CURRENT_REQUEST.get() or LEDGER_REQUEST_ID, endpoint, units
            ),
            credentials=auth.credentials,
        ),
        oauth=auth,
        limiter=RateLimiter(clk, settings.limits.rate_limit_per_min),
    )


def harden_logging() -> None:
    """Keep secrets out of logs after the MCP SDK installs its INFO handlers.

    httpx logs every request URL at INFO, and the API key travels as ?key=.
    """
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())


class LimitedServer:
    """Registers every tool behind the RateLimiter and the per-call quota report (B30).

    Tools and resources also run one at a time under a single lock (issue #66): the MCP SDK runs
    synchronous handlers in worker threads, and they all share the one SQLite connection, which
    must not be used by two threads at once (infra/db.connect). Overlapping calls queue.
    """

    def __init__(self, server: Any, rt: Runtime) -> None:
        self._server = server
        self._rt = rt
        self._lock = threading.Lock()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._server, name)

    def tool(self, *args: Any, **kwargs: Any) -> Callable[[Any], Any]:
        register = self._server.tool(*args, **kwargs)

        def decorate(fn: Any) -> Any:
            return register(self._wrap(fn))

        return decorate

    def resource(self, *args: Any, **kwargs: Any) -> Callable[[Any], Any]:
        register = self._server.resource(*args, **kwargs)

        def decorate(fn: Any) -> Any:
            return register(self._serialised(fn))

        return decorate

    async def _acquire_async(self) -> None:
        """Wait for the lock without blocking the event loop; cancellation never leaks it."""
        while not self._lock.acquire(blocking=False):
            await asyncio.sleep(LOCK_POLL_S)

    def _serialised(self, fn: Any) -> Any:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def run_async(*args: Any, **kwargs: Any) -> Any:
                await self._acquire_async()
                try:
                    return await fn(*args, **kwargs)
                finally:
                    self._lock.release()

            return run_async

        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                return fn(*args, **kwargs)

        return run

    def _begin(self) -> tuple[Any, Any]:
        """Set a fresh request id and pass the rate limiter; returns (token, refusal)."""
        token = CURRENT_REQUEST.set(uuid.uuid4().hex)
        try:
            self._rt.limiter.acquire("default")
        except RateLimited as err:
            return token, tools_pkg.rate_limited(
                self._rt.guard.status().remaining, err.message, err.next_step
            )
        return token, None

    def _finish(self, result: Any) -> Any:
        rid = CURRENT_REQUEST.get() or LEDGER_REQUEST_ID
        spent = self._rt.ledger.spent_for(rid)
        return tools_pkg.with_quota(result, spent, self._rt.guard.status().remaining)

    def _wrap(self, fn: Any) -> Any:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def run_async(*args: Any, **kwargs: Any) -> Any:
                await self._acquire_async()
                token, refusal = self._begin()
                try:
                    return (
                        refusal if refusal is not None else self._finish(await fn(*args, **kwargs))
                    )
                finally:
                    CURRENT_REQUEST.reset(token)
                    self._lock.release()

            return run_async

        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                token, refusal = self._begin()
                try:
                    return refusal if refusal is not None else self._finish(fn(*args, **kwargs))
                finally:
                    CURRENT_REQUEST.reset(token)

        return run


def auth_status_data(rt: Runtime) -> dict[str, Any]:
    """has_token, scopes, expires_at and channel_present; never a token value (SEC-11)."""
    status = rt.oauth.auth_status()
    channel_present: bool | None = None
    if status.has_token:
        try:
            channel_present = rt.provider.my_channel() is not None
        except YtmcpError:
            channel_present = None
    return {
        "has_token": bool(status.has_token),
        "scopes": [str(s) for s in status.scopes],
        "expires_at": status.expires_at.isoformat() if status.expires_at else None,
        "channel_present": channel_present,
    }


def cached_video(rt: Runtime, video_id: str) -> dict[str, Any] | None:
    """Cached normalised video metadata, or None; never calls the API."""
    return rt.cache.get(f"video:{video_id}", "video")


def build_server(
    settings: Settings,
    clock: Clock | None = None,
    *,
    provider: YouTubeProvider | None = None,
    oauth: Any = None,
) -> FastMCP:
    """Build and configure the FastMCP server instance."""
    server = FastMCP("ytmcp")
    harden_logging()
    rt = build_runtime(settings, clock=clock, provider=provider, oauth=oauth)
    gate = ConfirmationGate(
        rt.conn,
        rt.clock,
        load_or_create_secret(settings.data_dir / "gate.key"),
        mode=settings.approval.mode,
        page=LoopbackApprovalServer(),
        audit=rt.audit,
        ttl_minutes=settings.playlist.proposal_ttl_min,
    )
    playlists = PlaylistService(
        rt.provider,
        rt.guard,
        rt.conn,
        rt.clock,
        settings,
        cache=rt.cache,
        gate=gate,
        audit=rt.audit,
    )
    deps = ToolDeps(
        quota_status=rt.guard.status,
        playlist_service=playlists,
        similarity_service=SimilarityService(rt.provider, rt.guard, rt.cache, rt.clock, settings),
        recommendation_service=RecommendationService(
            rt.provider, rt.guard, rt.cache, rt.clock, settings
        ),
        engagement_service=EngagementService(rt.provider, rt.guard, rt.cache, rt.clock, settings),
        auth_status=lambda: auth_status_data(rt),
        cached_video=lambda vid: cached_video(rt, vid),
        load_proposal=lambda pid: load_proposal(rt.conn, pid),
    )
    limited = LimitedServer(server, rt)
    for registrar in TOOL_REGISTRARS:
        registrar(limited, deps)
    for resource in RESOURCE_REGISTRARS:
        resource(limited, deps)
    return server
