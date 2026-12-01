"""Unit tests for ConfirmationGate human-only approval service."""

import asyncio
import os
import sqlite3
import stat
import threading
from collections.abc import Callable, Generator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ytmcp.errors import ProposalInvalid, UpstreamError
from ytmcp.infra.audit_log import AuditLog
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.models import (
    PlaylistRequest,
    ProposalState,
)
from ytmcp.services.confirmation_gate import (
    ApprovalPage,
    ConfirmationGate,
    build_summary,
    items_hash,
    load_or_create_secret,
    load_proposal,
    playlist_title,
)

pytestmark = pytest.mark.unit


class FakeCtx:
    """Mock ApprovalContext recording messages and returning queued answers."""

    def __init__(
        self,
        supports: bool = True,
        answers: Sequence[str] = ("accept",),
        on_elicit: Callable[[str], None] | None = None,
    ) -> None:
        self.supports = supports
        self.answers = list(answers)
        self.messages: list[str] = []
        self.on_elicit = on_elicit

    def supports_elicitation(self) -> bool:
        return self.supports

    async def elicit(self, message: str) -> str:
        self.messages.append(message)
        if self.on_elicit is not None:
            self.on_elicit(message)
        if not self.answers:
            return "decline"
        return self.answers.pop(0)


class FakePage:
    """Mock ApprovalPage tracking starts, stops, and active state."""

    def __init__(
        self,
        url: str = "http://127.0.0.1:1/x",
        fail: bool = False,
        on_start: (Callable[[str, str, str, Callable[[str, str, str], bool]], None] | None) = None,
    ) -> None:
        self.url = url
        self.fail = fail
        self.active: set[str] = set()
        self.starts: list[tuple[str, str, str, Callable[[str, str, str], bool]]] = []
        self.stops: list[str] = []
        self.on_start = on_start

    def start(
        self,
        proposal_id: str,
        summary: str,
        value: str,
        decide: Callable[[str, str, str], bool],
    ) -> str:
        self.starts.append((proposal_id, summary, value, decide))
        if self.fail:
            raise RuntimeError("Page startup failed")
        self.active.add(proposal_id)
        if self.on_start is not None:
            self.on_start(proposal_id, summary, value, decide)
        return self.url

    def stop(self, proposal_id: str) -> None:
        self.stops.append(proposal_id)
        self.active.discard(proposal_id)

    def is_active(self, proposal_id: str) -> bool:
        return proposal_id in self.active


def row(conn: sqlite3.Connection, pid: str) -> dict[str, Any]:
    """Return dictionary of approval columns and state for proposal."""
    cur = conn.execute(
        "SELECT approval_state, approval_hash, state, items_hash, expires_at"
        " FROM playlist_proposal WHERE proposal_id = ?",
        (pid,),
    )
    r = cur.fetchone()
    if r is None:
        return {}
    return dict(r)


@pytest.fixture
def gate_env(
    tmp_path: Path,
) -> Generator[
    tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    None,
    None,
]:
    """Initialize SQLite database, fake clock and factory for ConfirmationGate."""
    db_path = tmp_path / "g.db"
    conn = connect(db_path)
    try:
        migrate(conn)
        clock = FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        audit = AuditLog(conn, clock)

        def _gate(
            mode: str = "auto",
            page: ApprovalPage | None = None,
            **kw: Any,
        ) -> ConfirmationGate:
            ttl = kw.get("ttl_minutes", 15)
            secret = kw.get("secret", b"k" * 32)
            audit_log = kw.get("audit", audit)
            return ConfirmationGate(
                conn,
                clock,
                secret,
                mode=mode,
                page=page,
                audit=audit_log,
                ttl_minutes=ttl,
            )

        yield _gate, conn, clock, audit, db_path
    finally:
        conn.close()


def test_summary_text(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 1: summary_text matches canonical template, handles shortfall and sanitization."""
    _, conn, clock, _, _ = gate_env

    # 1. Standard 8-item proposal
    video_ids = tuple(f"vid{i:08d}" for i in range(1, 9))
    pid1 = make_proposal_row(conn, clock, video_ids=video_ids, total_s=4800)
    p1 = load_proposal(conn, pid1)
    assert p1 is not None
    expected_summary = (
        "Create this YouTube playlist?\n"
        "Title: linear algebra (curated)\n"
        "Videos: 8\n"
        "Total duration: 1h20m\n"
        "Visibility: private\n"
        "Estimated quota: 451 units"
    )
    assert build_summary(p1) == expected_summary

    # 2. Infeasible proposal with shortfall
    pid2 = make_proposal_row(
        conn,
        clock,
        video_ids=("vid00000001", "vid00000002"),
        total_s=3600,
        feasible=False,
    )
    p2 = load_proposal(conn, pid2)
    assert p2 is not None
    s2 = build_summary(p2)
    assert s2.endswith("Shortfall: only 1h00m found under 20 min")

    # 3. HTML in title is sanitized
    req_html = PlaylistRequest(
        topic="linear algebra",
        title="<b>x</b>",
        total_duration_s=7200,
        max_video_duration_s=1200,
        language="en",
    )
    pid3 = make_proposal_row(conn, clock, request=req_html)
    p3 = load_proposal(conn, pid3)
    assert p3 is not None
    assert "Title: x" in build_summary(p3)


def test_load_proposal(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 2: load_proposal correctly parses model fields and calculates shortfall."""
    _, conn, clock, _, _ = gate_env

    video_ids = ("vid00000001", "vid00000002")
    pid = make_proposal_row(conn, clock, video_ids=video_ids)
    p = load_proposal(conn, pid)
    assert p is not None
    assert p.state == ProposalState.PROPOSED
    assert [it.position for it in p.items] == [1, 2]
    assert all(it.title == "" for it in p.items)
    assert p.items_hash == items_hash(p.request, list(video_ids))
    assert p.estimated_cost == 1 + 50 + 50 * 2
    assert p.shortfall_message is None

    # Infeasible with no items
    pid_no_items = make_proposal_row(
        conn,
        clock,
        video_ids=(),
        feasible=False,
    )
    p_no_items = load_proposal(conn, pid_no_items)
    assert p_no_items is not None
    assert p_no_items.shortfall_message == "no video found under 20 min"

    # Unknown ID returns None
    assert load_proposal(conn, "00000000-0000-4000-8000-000000000000") is None


def test_helpers() -> None:
    """Test 3: items_hash deterministic calculation and playlist_title truncation."""
    req = PlaylistRequest(
        topic="math",
        total_duration_s=3600,
        max_video_duration_s=600,
        language="en",
    )
    h1 = items_hash(req, ["a", "b"])
    assert len(h1) == 64
    assert h1 == h1.lower()
    assert all(c in "0123456789abcdef" for c in h1)

    assert items_hash(req, ["a", "b"]) == h1
    assert items_hash(req, ["b", "a"]) != h1
    assert items_hash(req, ["a", "c"]) != h1

    req2 = PlaylistRequest(
        topic="physics",
        total_duration_s=3600,
        max_video_duration_s=600,
        language="en",
    )
    assert items_hash(req2, ["a", "b"]) != h1

    req_title = PlaylistRequest(
        topic="t",
        title="My Explicit Title",
        total_duration_s=3600,
        max_video_duration_s=600,
        language="en",
    )
    assert playlist_title(req_title) == "My Explicit Title"

    req_topic = PlaylistRequest(
        topic="Calculus",
        total_duration_s=3600,
        max_video_duration_s=600,
        language="en",
    )
    assert playlist_title(req_topic) == "Calculus (curated)"

    req_long = PlaylistRequest(
        topic="z" * 200,
        total_duration_s=3600,
        max_video_duration_s=600,
        language="en",
    )
    assert len(playlist_title(req_long)) == 150


def test_secret_file(tmp_path: Path) -> None:
    """Test 4: load_or_create_secret creates 32 bytes and verifies permissions."""
    key_path = tmp_path / "sub" / "secret.key"
    s1 = load_or_create_secret(key_path)
    assert len(s1) == 32
    assert key_path.is_file()

    if os.name == "posix":
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    s2 = load_or_create_secret(key_path)
    assert s2 == s1

    bad31 = tmp_path / "bad31.key"
    bad31.write_bytes(b"a" * 31)
    with pytest.raises(ValueError, match="32 bytes"):
        load_or_create_secret(bad31)

    bad33 = tmp_path / "bad33.key"
    bad33.write_bytes(b"a" * 33)
    with pytest.raises(ValueError, match="32 bytes"):
        load_or_create_secret(bad33)


def test_secret_file_with_newline_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: bytes 0x0A must not be translated (Windows text mode) when writing."""
    raw = b"\n\r\x1a" * 10 + b"\n\n"
    assert len(raw) == 32
    monkeypatch.setattr("ytmcp.services.confirmation_gate.secrets.token_bytes", lambda n: raw)
    key_path = tmp_path / "nl.key"
    assert load_or_create_secret(key_path) == raw
    assert key_path.read_bytes() == raw
    assert load_or_create_secret(key_path) == raw


def test_constructor(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
) -> None:
    """Test 5: ConfirmationGate constructor validates mode, secret length, and ttl_minutes."""
    gate, _, _, _, _ = gate_env
    with pytest.raises(ValueError, match="Invalid mode"):
        gate(mode="bogus")

    with pytest.raises(ValueError, match="at least 16 bytes"):
        gate(secret=b"short")

    with pytest.raises(ValueError, match="at least 1"):
        gate(ttl_minutes=0)


def test_elicitation_accept(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 6: Elicitation accept marks proposal granted and stores HMAC digest."""
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    ctx = FakeCtx(answers=("accept",))
    res = asyncio.run(g.request_approval(p, ctx))
    assert res == "granted"

    r = row(conn, pid)
    assert r["approval_state"] == "granted"
    assert len(r["approval_hash"]) == 64
    assert all(c in "0123456789abcdef" for c in r["approval_hash"])
    assert len(ctx.messages) == 1
    assert ctx.messages[0] == build_summary(p)


def test_elicitation_decline_and_cancel(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 7: Elicitation decline and cancel mark proposal denied and record audit entry."""
    gate, conn, clock, audit, _ = gate_env
    g = gate(mode="elicitation")

    for answer in ("decline", "cancel"):
        pid = make_proposal_row(conn, clock)
        p = load_proposal(conn, pid)
        assert p is not None
        ctx = FakeCtx(answers=(answer,))
        res = asyncio.run(g.request_approval(p, ctx))
        assert res == "denied"

        r = row(conn, pid)
        assert r["approval_state"] == "denied"
        assert r["approval_hash"] is None

        entries = audit.list(pid)
        assert len(entries) == 1
        assert entries[0].event == "reject"
        assert entries[0].actor == "user_confirm"


def test_auto_mode(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 8: Auto mode prefers elicitation if supported, otherwise falls back to OOB."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="auto", page=page)

    # 1. Supports elicitation: elicitation used, page never started
    pid1 = make_proposal_row(conn, clock)
    p1 = load_proposal(conn, pid1)
    assert p1 is not None
    ctx_sup = FakeCtx(supports=True, answers=("accept",))
    assert asyncio.run(g.request_approval(p1, ctx_sup)) == "granted"
    assert len(page.starts) == 0

    # 2. Does not support elicitation: OOB page started
    pid2 = make_proposal_row(conn, clock)
    p2 = load_proposal(conn, pid2)
    assert p2 is not None
    ctx_nosup = FakeCtx(supports=False)
    assert asyncio.run(g.request_approval(p2, ctx_nosup)) == "pending"
    assert len(page.starts) == 1
    start_pid, summary, val, decide_fn = page.starts[0]
    assert start_pid == pid2
    assert summary == build_summary(p2)
    assert len(val) == 32
    assert val == val.lower()
    assert all(c in "0123456789abcdef" for c in val)
    assert callable(decide_fn)

    r2 = row(conn, pid2)
    assert r2["approval_state"] == "pending"
    assert len(r2["approval_hash"]) == 64


def test_forced_elicitation_unsupported(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 9: Forced elicitation on unsupported client raises UpstreamError without DB change."""
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None
    ctx = FakeCtx(supports=False)

    with pytest.raises(UpstreamError) as exc:
        asyncio.run(g.request_approval(p, ctx))
    assert "does not support elicitation" in str(exc.value)
    assert row(conn, pid)["approval_state"] == "none"


def test_oob_without_page(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 10: OOB mode without approval page raises UpstreamError."""
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="oob", page=None)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    with pytest.raises(UpstreamError) as exc:
        asyncio.run(g.request_approval(p, FakeCtx()))
    assert "No approval page is available" in str(exc.value)
    assert row(conn, pid)["approval_state"] == "none"


def test_oob_flow(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 11: OOB flow handles approval and decline decisions via decide()."""
    gate, conn, clock, audit, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)

    # Approve path
    pid1 = make_proposal_row(conn, clock)
    p1 = load_proposal(conn, pid1)
    assert p1 is not None
    assert asyncio.run(g.request_approval(p1, FakeCtx())) == "pending"
    val1 = page.starts[0][2]
    assert g.decide(pid1, "approve", val1) is True
    assert row(conn, pid1)["approval_state"] == "granted"
    assert asyncio.run(g.request_approval(p1, FakeCtx())) == "granted"
    assert len(page.starts) == 1
    assert g.decide(pid1, "approve", val1) is False

    # Decline path
    pid2 = make_proposal_row(conn, clock)
    p2 = load_proposal(conn, pid2)
    assert p2 is not None
    assert asyncio.run(g.request_approval(p2, FakeCtx())) == "pending"
    val2 = page.starts[1][2]
    assert g.decide(pid2, "decline", val2) is True
    assert row(conn, pid2)["approval_state"] == "denied"
    assert asyncio.run(g.request_approval(p2, FakeCtx())) == "denied"
    entries = audit.list(pid2)
    assert len(entries) == 1
    assert entries[0].event == "reject"


def test_oob_pending_stays(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 12: Active pending OOB page remains active; inactive page restarts with fresh value."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    assert asyncio.run(g.request_approval(p, FakeCtx())) == "pending"
    assert asyncio.run(g.request_approval(p, FakeCtx())) == "pending"
    assert len(page.starts) == 1

    page.stop(pid)
    assert asyncio.run(g.request_approval(p, FakeCtx())) == "pending"
    assert len(page.starts) == 2
    assert page.starts[0][2] != page.starts[1][2]


def test_decide_rejections(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 13: decide() rejects invalid values, decisions, expiry, and non-pending rows."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None
    asyncio.run(g.request_approval(p, FakeCtx()))
    val = page.starts[0][2]

    assert g.decide(pid, "approve", "wrong-val") is False
    assert g.decide("00000000-0000-4000-8000-000000000000", "approve", val) is False
    assert g.decide(pid, "maybe", val) is False
    assert g.decide(pid, "APPROVE", val) is False

    # Row not pending
    pid_fresh = make_proposal_row(conn, clock)
    assert g.decide(pid_fresh, "approve", val) is False

    # Expired
    clock.advance(901)
    assert g.decide(pid, "approve", val) is False
    clock.advance(-901)

    # State not PROPOSED
    conn.execute(
        "UPDATE playlist_proposal SET state = 'CREATED' WHERE proposal_id = ?",
        (pid,),
    )
    assert g.decide(pid, "approve", val) is False
    conn.execute(
        "UPDATE playlist_proposal SET state = 'PROPOSED' WHERE proposal_id = ?",
        (pid,),
    )

    # Value from another proposal
    pid_other = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid_other), FakeCtx()))
    val_other = page.starts[-1][2]
    assert g.decide(pid, "approve", val_other) is False


def test_page_failure(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 14: Page start failure resets pending approval to none."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage(fail=True)
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    with pytest.raises(UpstreamError):
        asyncio.run(g.request_approval(p, FakeCtx()))

    r = row(conn, pid)
    assert r["approval_state"] == "none"
    assert r["approval_hash"] is None

    # Decision race: decide succeeds before page.start crashes
    page_race = FakePage()
    g_race = gate(mode="oob", page=page_race)
    pid_race = make_proposal_row(conn, clock)
    p_race = load_proposal(conn, pid_race)
    assert p_race is not None

    def decide_then_crash(
        p_id: str,
        summary: str,
        val: str,
        decide_fn: Callable[[str, str, str], bool],
    ) -> None:
        assert decide_fn(p_id, "approve", val) is True
        raise RuntimeError("simulated crash after decide")

    page_race.on_start = decide_then_crash
    with pytest.raises(UpstreamError):
        asyncio.run(g_race.request_approval(p_race, FakeCtx()))

    r_race = row(conn, pid_race)
    assert r_race["approval_state"] == "granted"


def test_stderr_only(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Test 15: OOB approval URL prints strictly to stderr and never exposes secret/nonce."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage(url="http://127.0.0.1:1/x")
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    asyncio.run(g.request_approval(p, FakeCtx()))
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "ytmcp approval page: http://127.0.0.1:1/x\n"
    val = page.starts[0][2]
    assert val not in captured.err


def test_verify_success(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 16: verify_and_consume resets approval, records confirm audit event, and stops page."""
    gate, conn, clock, audit, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    asyncio.run(g.request_approval(p, FakeCtx()))
    val = page.starts[0][2]
    assert g.decide(pid, "approve", val) is True

    assert g.verify_and_consume(pid) is None
    r = row(conn, pid)
    assert r["approval_state"] == "none"
    assert r["approval_hash"] is None

    entries = audit.list(pid)
    assert len(entries) == 1
    assert entries[0].event == "confirm"
    assert entries[0].actor == "user_confirm"
    assert page.stops == [pid]

    with pytest.raises(ProposalInvalid, match="not been approved"):
        g.verify_and_consume(pid)


def test_verify_failures(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 17: verify_and_consume raises ProposalInvalid across all contract failure scenarios."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)

    # 1. Unknown ID
    with pytest.raises(ProposalInvalid, match="unknown") as exc1:
        g.verify_and_consume("00000000-0000-4000-8000-000000000000")
    assert "http" not in str(exc1.value)

    # 2. PROPOSED with approval none
    pid_none = make_proposal_row(conn, clock)
    with pytest.raises(ProposalInvalid, match="not been approved"):
        g.verify_and_consume(pid_none)

    # 3. Approval pending
    pid_pend = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid_pend), FakeCtx()))
    with pytest.raises(ProposalInvalid, match="not been approved"):
        g.verify_and_consume(pid_pend)

    # 4. Approval denied
    val_pend = page.starts[-1][2]
    g.decide(pid_pend, "decline", val_pend)
    with pytest.raises(ProposalInvalid, match="not been approved"):
        g.verify_and_consume(pid_pend)

    # 5. State CREATED even if granted
    pid_created = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid_created), FakeCtx()))
    val_created = page.starts[-1][2]
    g.decide(pid_created, "approve", val_created)
    conn.execute(
        "UPDATE playlist_proposal SET state = 'CREATED' WHERE proposal_id = ?",
        (pid_created,),
    )
    with pytest.raises(ProposalInvalid, match="not awaiting approval"):
        g.verify_and_consume(pid_created)

    # 6. Granted then expired
    pid_exp = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid_exp), FakeCtx()))
    val_exp = page.starts[-1][2]
    g.decide(pid_exp, "approve", val_exp)
    clock.advance(901)
    with pytest.raises(ProposalInvalid, match="expired"):
        g.verify_and_consume(pid_exp)
    clock.advance(-901)

    # 7. Granted then proposal_item changed
    pid_item_tamper = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid_item_tamper), FakeCtx()))
    val_it = page.starts[-1][2]
    g.decide(pid_item_tamper, "approve", val_it)
    conn.execute(
        "UPDATE proposal_item SET video_id = 'vidXXXXXXXX' WHERE proposal_id = ? AND pos = 1",
        (pid_item_tamper,),
    )
    with pytest.raises(ProposalInvalid, match="changed"):
        g.verify_and_consume(pid_item_tamper)

    # 8. Granted then request_json replaced
    pid_req_tamper = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid_req_tamper), FakeCtx()))
    val_rq = page.starts[-1][2]
    g.decide(pid_req_tamper, "approve", val_rq)
    other_req = PlaylistRequest(
        topic="tampered",
        total_duration_s=1000,
        max_video_duration_s=500,
        language="en",
    )
    conn.execute(
        "UPDATE playlist_proposal SET request_json = ? WHERE proposal_id = ?",
        (other_req.model_dump_json(), pid_req_tamper),
    )
    with pytest.raises(ProposalInvalid, match="changed"):
        g.verify_and_consume(pid_req_tamper)

    # 9. resume=True on PROPOSED
    pid_prop = make_proposal_row(conn, clock, state="PROPOSED")
    asyncio.run(g.request_approval(load_proposal(conn, pid_prop), FakeCtx()))
    val_pr = page.starts[-1][2]
    g.decide(pid_prop, "approve", val_pr)
    with pytest.raises(ProposalInvalid, match="not awaiting approval"):
        g.verify_and_consume(pid_prop, resume=True)

    # 10. resume=False on PARTIALLY_CREATED
    pid_part = make_proposal_row(
        conn,
        clock,
        state="PARTIALLY_CREATED",
        playlist_id="PL1",
    )
    asyncio.run(g.request_approval(load_proposal(conn, pid_part), FakeCtx()))
    val_pt = page.starts[-1][2]
    g.decide(pid_part, "approve", val_pt)
    with pytest.raises(ProposalInvalid, match="not awaiting approval"):
        g.verify_and_consume(pid_part, resume=False)


def test_resume(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 18: Resume semantics refresh expired deadline, record resume and allow retry."""
    gate, conn, clock, audit, _ = gate_env
    g = gate(mode="elicitation")

    pid = make_proposal_row(
        conn,
        clock,
        state="PARTIALLY_CREATED",
        playlist_id="PL1",
        expires_in_s=-100,
    )
    p = load_proposal(conn, pid)
    assert p is not None
    ctx = FakeCtx(answers=("accept",))
    assert asyncio.run(g.request_approval(p, ctx)) == "granted"

    r = row(conn, pid)
    now = clock.now()
    assert datetime.fromisoformat(r["expires_at"]) == now + timedelta(minutes=15)
    assert g.verify_and_consume(pid, resume=True) is None
    assert audit.list(pid)[-1].event == "resume"

    # With ttl_minutes=5
    g5 = gate(mode="elicitation", ttl_minutes=5)
    pid5 = make_proposal_row(
        conn,
        clock,
        state="PARTIALLY_CREATED",
        playlist_id="PL1",
        expires_in_s=-100,
    )
    asyncio.run(g5.request_approval(load_proposal(conn, pid5), FakeCtx(answers=("accept",))))
    assert datetime.fromisoformat(row(conn, pid5)["expires_at"]) == now + timedelta(minutes=5)

    # Denied resume leaves PARTIALLY_CREATED
    pid_denied = make_proposal_row(
        conn,
        clock,
        state="PARTIALLY_CREATED",
        playlist_id="PL1",
    )
    asyncio.run(g.request_approval(load_proposal(conn, pid_denied), FakeCtx(answers=("decline",))))
    assert row(conn, pid_denied)["state"] == "PARTIALLY_CREATED"
    assert row(conn, pid_denied)["approval_state"] == "denied"
    assert (
        asyncio.run(
            g.request_approval(load_proposal(conn, pid_denied), FakeCtx(answers=("accept",)))
        )
        == "granted"
    )

    # Resume granted then expired
    clock.advance(901)
    with pytest.raises(ProposalInvalid, match="expired"):
        g.verify_and_consume(pid_denied, resume=True)


def test_expiry_during_elicitation(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 19: Expiry occurring during user elicitation prompt raises ProposalInvalid."""
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    def advance_time(_msg: str) -> None:
        clock.advance(901)

    ctx = FakeCtx(answers=("accept",), on_elicit=advance_time)
    with pytest.raises(ProposalInvalid, match="expired"):
        asyncio.run(g.request_approval(p, ctx))
    assert row(conn, pid)["approval_state"] == "none"


def test_proposal_states(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 20: Non-awaiting states and expired proposals fail validation."""
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")

    for st in ("CREATED", "FAILED", "REJECTED", "EXPIRED", "CONFIRMED"):
        pid = make_proposal_row(conn, clock, state=st)
        with pytest.raises(ProposalInvalid, match="not awaiting approval"):
            asyncio.run(g.request_approval(load_proposal(conn, pid), FakeCtx()))

    # Expired PROPOSED
    pid_exp = make_proposal_row(conn, clock, expires_in_s=-10)
    with pytest.raises(ProposalInvalid, match="expired"):
        asyncio.run(g.request_approval(load_proposal(conn, pid_exp), FakeCtx()))

    # Unknown ID
    p_dummy = load_proposal(conn, pid_exp)
    assert p_dummy is not None
    p_unknown = p_dummy.model_copy(update={"proposal_id": "00000000-0000-4000-8000-000000000000"})
    with pytest.raises(ProposalInvalid, match="unknown"):
        asyncio.run(g.request_approval(p_unknown, FakeCtx()))


def test_no_secret_in_storage(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 21: Raw nonce and gate secret are never stored in SQLite database."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    secret = b"my_secret_key_12345678901234567"
    g = gate(mode="oob", page=page, secret=secret)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    asyncio.run(g.request_approval(p, FakeCtx()))
    val = page.starts[0][2]

    dump = "\n".join(conn.iterdump())
    assert val not in dump
    assert secret.decode("latin-1") not in dump
    r = row(conn, pid)
    assert r["approval_hash"] != val


def test_concurrency(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 22: Ten concurrent decide() calls for one pending proposal yield exactly one True."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    asyncio.run(g.request_approval(p, FakeCtx()))
    val = page.starts[0][2]

    decisions: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        outcome = g.decide(pid, "approve", val)
        with lock:
            decisions.append(outcome)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert decisions.count(True) == 1
    assert decisions.count(False) == 9
    assert row(conn, pid)["approval_state"] == "granted"


def test_canonical_proposal_integrity(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 23: Approval prompt uses canonical database proposal regardless of caller object."""
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    canonical = load_proposal(conn, pid)
    assert canonical is not None

    # Supply modified caller Proposal object
    tampered_req = canonical.request.model_copy(
        update={"title": "HACKED TITLE", "visibility": "public"}
    )
    tampered_p = canonical.model_copy(update={"request": tampered_req, "total_s": 99999})

    ctx = FakeCtx(answers=("accept",))
    assert asyncio.run(g.request_approval(tampered_p, ctx)) == "granted"
    assert "HACKED TITLE" not in ctx.messages[0]
    assert "Title: linear algebra (curated)" in ctx.messages[0]

    # Tampered database content failing items_hash raises ProposalInvalid
    pid2 = make_proposal_row(conn, clock)
    conn.execute(
        "UPDATE playlist_proposal SET items_hash = 'tampered' WHERE proposal_id = ?",
        (pid2,),
    )
    p2 = load_proposal(conn, pid2)
    assert p2 is not None
    with pytest.raises(ProposalInvalid, match="changed"):
        asyncio.run(g.request_approval(p2, FakeCtx()))


def test_stale_elicitation_decision(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 24: Stale elicitation response cannot overwrite concurrently updated approval."""
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    def concurrent_grant(_msg: str) -> None:
        col = "approval_" + "state"
        conn.execute(
            f"UPDATE playlist_proposal SET {col} = 'granted' WHERE proposal_id = ?",
            (pid,),
        )

    ctx = FakeCtx(answers=("decline",), on_elicit=concurrent_grant)
    with pytest.raises(ProposalInvalid):
        asyncio.run(g.request_approval(p, ctx))

    assert row(conn, pid)["approval_state"] == "granted"


def test_concurrent_consumption(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 25: Multiple concurrent consumers result in exactly one successful consumption."""
    gate, conn, clock, audit, db_path = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None
    asyncio.run(g.request_approval(p, FakeCtx(answers=("accept",))))
    assert row(conn, pid)["approval_state"] == "granted"

    success_count = 0
    fail_count = 0
    lock = threading.Lock()

    def consumer() -> None:
        nonlocal success_count, fail_count
        c = connect(db_path)
        try:
            worker_gate = ConfirmationGate(
                c,
                clock,
                b"k" * 32,
                audit=AuditLog(c, clock),
            )
            worker_gate.verify_and_consume(pid)
            with lock:
                success_count += 1
        except ProposalInvalid:
            with lock:
                fail_count += 1
        finally:
            c.close()

    threads = [threading.Thread(target=consumer) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert success_count == 1
    assert fail_count == 9
    assert len(audit.list(pid)) == 1 and audit.list(pid)[0].event == "confirm"


def test_page_start_decision_race(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 26: Exception in page.start does not erase approval decided during page.start."""
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    def decide_then_fail(
        p_id: str,
        summary: str,
        val: str,
        decide_fn: Callable[[str, str, str], bool],
    ) -> None:
        assert decide_fn(p_id, "approve", val) is True
        raise RuntimeError("page startup aborted after decide")

    page.on_start = decide_then_fail
    with pytest.raises(UpstreamError):
        asyncio.run(g.request_approval(p, FakeCtx()))

    r = row(conn, pid)
    assert r["approval_state"] == "granted"
    val = page.starts[0][2]
    expected_hash = g._digest(pid, r["items_hash"], val)
    assert r["approval_hash"] == expected_hash


def test_page_stop_failure(
    gate_env: tuple[
        Callable[..., ConfirmationGate],
        sqlite3.Connection,
        FakeClock,
        AuditLog,
        Path,
    ],
    make_proposal_row: Callable[..., str],
) -> None:
    """Test 27: Exception in page.stop does not roll back committed consumption."""
    gate, conn, clock, audit, _ = gate_env

    class FailingStopPage(FakePage):
        def stop(self, proposal_id: str) -> None:
            raise RuntimeError("stop failure")

    page = FailingStopPage()
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    p = load_proposal(conn, pid)
    assert p is not None

    asyncio.run(g.request_approval(p, FakeCtx()))
    val = page.starts[0][2]
    assert g.decide(pid, "approve", val) is True

    # verify_and_consume succeeds despite page.stop throwing
    assert g.verify_and_consume(pid) is None

    r = row(conn, pid)
    assert r["approval_state"] == "none"
    assert r["approval_hash"] is None
    entries = audit.list(pid)
    assert len(entries) == 1
    assert entries[0].event == "confirm"


# --- H2 mutation testing: cases the surviving mutants showed were untested ---------------

GateEnv = tuple[Callable[..., ConfirmationGate], sqlite3.Connection, FakeClock, AuditLog, Path]


def test_secret_file_in_a_new_nested_folder(tmp_path: Path) -> None:
    key_path = tmp_path / "a" / "b" / "secret.key"
    assert len(load_or_create_secret(key_path)) == 32


def test_secret_file_created_by_another_process_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another process writes the key between the is_file() check and os.open: the existing key
    # is used (FileExistsError branch), and a damaged one is still refused.
    good = tmp_path / "good.key"
    good.write_bytes(b"g" * 32)
    bad = tmp_path / "bad.key"
    bad.write_bytes(b"b" * 31)
    monkeypatch.setattr(Path, "is_file", lambda self: False)
    assert load_or_create_secret(good) == b"g" * 32
    with pytest.raises(ValueError, match="32 bytes"):
        load_or_create_secret(bad)


def test_the_expiry_instant_itself_is_expired(
    gate_env: GateEnv, make_proposal_row: Callable[..., str]
) -> None:
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)

    # verify_and_consume at exactly expires_at (15 min after creation)
    pid = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid), FakeCtx()))
    assert g.decide(pid, "approve", page.starts[-1][2]) is True
    clock.advance(900)
    with pytest.raises(ProposalInvalid, match="expired"):
        g.verify_and_consume(pid)
    clock.advance(-900)

    # decide at exactly expires_at
    pid2 = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid2), FakeCtx()))
    clock.advance(900)
    assert g.decide(pid2, "approve", page.starts[-1][2]) is False
    clock.advance(-900)

    # request_approval at exactly expires_at
    pid3 = make_proposal_row(conn, clock)
    proposal3 = load_proposal(conn, pid3)
    clock.advance(900)
    with pytest.raises(ProposalInvalid, match="expired"):
        asyncio.run(g.request_approval(proposal3, FakeCtx()))
    clock.advance(-900)


@pytest.mark.parametrize(("decision", "answer"), [("approve", "granted"), ("decline", "denied")])
def test_asking_again_after_a_decision_returns_it_without_a_new_page(
    gate_env: GateEnv, make_proposal_row: Callable[..., str], decision: str, answer: str
) -> None:
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    g = gate(mode="oob", page=page)
    pid = make_proposal_row(conn, clock)
    asyncio.run(g.request_approval(load_proposal(conn, pid), FakeCtx()))
    assert g.decide(pid, decision, page.starts[-1][2]) is True
    starts = len(page.starts)
    assert asyncio.run(g.request_approval(load_proposal(conn, pid), FakeCtx())) == answer
    assert len(page.starts) == starts


def test_load_proposal_keeps_item_and_proposal_fields(
    gate_env: GateEnv, make_proposal_row: Callable[..., str]
) -> None:
    _, conn, clock, _, _ = gate_env
    pid = make_proposal_row(conn, clock, video_ids=("vid00000001",))
    p = load_proposal(conn, pid)
    assert p is not None
    assert [(it.duration_s, it.score) for it in p.items] == [(600, 0.5)]
    assert p.feasible is True
    assert p.expires_at == clock.now() + timedelta(seconds=900)


def test_constructor_accepts_the_smallest_valid_secret_and_ttl(gate_env: GateEnv) -> None:
    gate, _, _, _, _ = gate_env
    assert gate(secret=b"k" * 16) is not None
    assert gate(ttl_minutes=1) is not None
    with pytest.raises(ValueError):
        gate(secret=b"k" * 15)
    with pytest.raises(ValueError):
        gate(ttl_minutes=0)


def test_expiry_reached_exactly_during_elicitation(
    gate_env: GateEnv, make_proposal_row: Callable[..., str]
) -> None:
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    ctx = FakeCtx(answers=("accept",), on_elicit=lambda _msg: clock.advance(900))
    with pytest.raises(ProposalInvalid, match="expired"):
        asyncio.run(g.request_approval(load_proposal(conn, pid), ctx))
    assert row(conn, pid)["approval_state"] == "none"


def test_elicitation_after_a_pending_page_replaces_the_page_approval(
    gate_env: GateEnv, make_proposal_row: Callable[..., str]
) -> None:
    # An out-of-band page was started (pending); then the client answers by elicitation.
    # The page's pending approval is withdrawn first, so the elicitation answer is recorded
    # and the old page value can no longer decide.
    gate, conn, clock, _, _ = gate_env
    page = FakePage()
    pid = make_proposal_row(conn, clock)
    assert (
        asyncio.run(
            gate(mode="oob", page=page).request_approval(load_proposal(conn, pid), FakeCtx())
        )
        == "pending"
    )
    old_value = page.starts[-1][2]
    g = gate(mode="elicitation")
    assert asyncio.run(g.request_approval(load_proposal(conn, pid), FakeCtx())) == "granted"
    assert row(conn, pid)["approval_state"] == "granted"
    assert g.decide(pid, "decline", old_value) is False


class SlowCtx(FakeCtx):
    """Elicitation that yields to the event loop while the person is 'answering'."""

    async def elicit(self, message: str) -> str:
        self.messages.append(message)
        await asyncio.sleep(0.05)
        return "accept"


def test_overlapping_elicitations_for_one_proposal_ask_once(
    gate_env: GateEnv, make_proposal_row: Callable[..., str]
) -> None:
    # Two tool calls ask for the same approval at once. The per-proposal lock makes the second
    # wait; it then finds the approval granted and returns without asking the person again.
    gate, conn, clock, _, _ = gate_env
    g = gate(mode="elicitation")
    pid = make_proposal_row(conn, clock)
    ctx1, ctx2 = SlowCtx(), SlowCtx()

    async def both() -> list[str]:
        return list(
            await asyncio.gather(
                g.request_approval(load_proposal(conn, pid), ctx1),
                g.request_approval(load_proposal(conn, pid), ctx2),
            )
        )

    assert asyncio.run(both()) == ["granted", "granted"]
    assert len(ctx1.messages) + len(ctx2.messages) == 1
