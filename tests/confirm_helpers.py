"""Shared setup for the B25 confirm and resume tests."""

import asyncio
import json
import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ytmcp.config import load_settings
from ytmcp.infra.audit_log import AuditLog
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.models import ConfirmResult
from ytmcp.providers.api_provider import CHANNEL_PARTS
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.providers.transport import fixture_key
from ytmcp.services.confirmation_gate import ApprovalPage, ConfirmationGate
from ytmcp.services.playlist_service import PlaylistService
from ytmcp.services.quota_guard import QuotaGuard

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
MY_CHANNEL = "UC" + "M" * 22
EIGHT = [f"vid0000000{i}" for i in range(1, 9)]


class FakeCtx:
    """ApprovalContext returning queued answers and recording the prompts."""

    def __init__(self, answers: Sequence[str] = ("accept",), supports: bool = True) -> None:
        self.answers = list(answers)
        self.supports = supports
        self.messages: list[str] = []

    def supports_elicitation(self) -> bool:
        return self.supports

    async def elicit(self, message: str) -> str:
        self.messages.append(message)
        return self.answers.pop(0) if self.answers else "decline"


def write_my_channel(fixture_dir: Path) -> None:
    params = {"part": CHANNEL_PARTS, "mine": "true"}
    payload = {
        "method": "channels_list",
        "args": params,
        "response": {
            "items": [
                {
                    "id": MY_CHANNEL,
                    "snippet": {"title": "Me", "publishedAt": "2020-01-01T00:00:00Z"},
                }
            ]
        },
    }
    (fixture_dir / f"{fixture_key('channels_list', params)}.json").write_text(json.dumps(payload))


class ConfirmEnv:
    """A temporary database, fake clock, fixture provider, real gate and service."""

    def __init__(self, tmp_path: Path, fixture_dir: Path) -> None:
        self.conn: sqlite3.Connection = connect(tmp_path / "c.db")
        migrate(self.conn)
        self.clock = FakeClock(NOW)
        self.audit = AuditLog(self.conn, self.clock)
        self.fixture_dir = fixture_dir
        write_my_channel(fixture_dir)
        self.provider: FixtureYouTubeProvider | None = None
        self.guard: QuotaGuard | None = None
        self.gate: ConfirmationGate | None = None

    def service(
        self,
        *,
        mode: str = "elicitation",
        page: ApprovalPage | None = None,
        env: dict[str, str] | None = None,
        provider: FixtureYouTubeProvider | None = None,
        **provider_kw: Any,
    ) -> PlaylistService:
        settings = load_settings(env=env or {})
        self.provider = provider or FixtureYouTubeProvider(self.fixture_dir, **provider_kw)
        self.guard = QuotaGuard(settings.quota, QuotaLedger(self.conn, self.clock), self.clock)
        self.gate = ConfirmationGate(
            self.conn, self.clock, b"k" * 32, mode=mode, page=page, audit=self.audit
        )
        return PlaylistService(
            self.provider,
            self.guard,
            self.conn,
            self.clock,
            settings,
            gate=self.gate,
            audit=self.audit,
        )

    def state(self, pid: str) -> str:
        row = self.conn.execute(
            "SELECT state FROM playlist_proposal WHERE proposal_id = ?", (pid,)
        ).fetchone()
        return str(row[0])

    def events(self, pid: str) -> list[str]:
        return [e.event for e in self.audit.list(pid)]

    def close(self) -> None:
        self.conn.close()


def confirm(svc: PlaylistService, pid: str, ctx: Any) -> ConfirmResult:
    return asyncio.run(svc.confirm(pid, ctx))


MakeRow = Callable[..., str]
