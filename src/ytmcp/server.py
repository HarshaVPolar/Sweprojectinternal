"""Composition root and MCP server setup."""

import logging
import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP  # type: ignore[attr-defined]
except ImportError:
    from mcp.server.mcpserver import MCPServer as FastMCP  # type: ignore[no-redef]

from ytmcp.config import Settings
from ytmcp.infra.approval_server import LoopbackApprovalServer
from ytmcp.infra.audit_log import AuditLog
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import Clock, SystemClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.logging_setup import RedactingFilter
from ytmcp.models import QuotaStatus
from ytmcp.providers.base import YouTubeProvider
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.providers.live import LiveTransport, LiveYouTubeProvider
from ytmcp.providers.recording import RecordingProvider
from ytmcp.services.confirmation_gate import ConfirmationGate, load_or_create_secret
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
) -> YouTubeProvider:
    """Create the YouTubeProvider selected by settings.provider.

    live and recording use the official API with api_key (or OAuth, once wired); without
    either, every read is refused with AUTH_REQUIRED before any request. recording also
    writes raw responses to raw_dir (git-ignored tests/fixtures/_raw by default).
    """
    if settings.provider == "fixture":
        f_dir = fixture_dir if fixture_dir is not None else DEFAULT_FIXTURE_DIR
        return FixtureYouTubeProvider(f_dir)
    if settings.provider in ("live", "recording"):
        transport = LiveTransport.from_settings(
            settings, api_key=api_key, quota_recorder=quota_recorder
        )
        if settings.provider == "live":
            return LiveYouTubeProvider(transport)
        return RecordingProvider(transport, raw_dir if raw_dir is not None else DEFAULT_RAW_DIR)
    raise ValueError(f"Unknown provider '{settings.provider}'")


TOOL_REGISTRARS: tuple[Callable[[Any, ToolDeps], None], ...] = (
    get_quota_status.register,
    propose_playlist.register,
    confirm_playlist.register,
    find_similar_videos.register,
    summarise_video.register,
    find_similar_channels.register,
    recommend_videos.register,
    analyse_engagement.register,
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


def build_runtime(
    settings: Settings,
    clock: Clock | None = None,
    provider: YouTubeProvider | None = None,
) -> Runtime:
    """Open the database under settings.data_dir, migrate it and build the shared services."""
    clk = clock if clock is not None else SystemClock(reset_tz=settings.quota.reset_tz)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(settings.data_dir / "ytmcp.db")
    migrate(conn)
    ledger = QuotaLedger(conn, clk)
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
                LEDGER_REQUEST_ID, endpoint, units
            ),
        ),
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


def build_server(settings: Settings, clock: Clock | None = None) -> FastMCP:
    """Build and configure the FastMCP server instance."""
    server = FastMCP("ytmcp")
    harden_logging()
    rt = build_runtime(settings, clock=clock)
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
        quota_status=lambda: stub_quota_status(settings, rt.clock),
        playlist_service=playlists,
        similarity_service=SimilarityService(rt.provider, rt.guard, rt.cache, rt.clock, settings),
        recommendation_service=RecommendationService(
            rt.provider, rt.guard, rt.cache, rt.clock, settings
        ),
        engagement_service=EngagementService(rt.provider, rt.guard, rt.cache, rt.clock, settings),
    )
    for registrar in TOOL_REGISTRARS:
        registrar(server, deps)
    return server
