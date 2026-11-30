"""Security tests for the loopback approval page and gate (B22, T-01, T-03 to T-06)."""

import asyncio
import re
import sqlite3
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from loopback_helpers import Recorder, csrf_of, request, split
from ytmcp.errors import ProposalInvalid
from ytmcp.infra.approval_server import LoopbackApprovalServer
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.services.confirmation_gate import ConfirmationGate, load_proposal

pytestmark = pytest.mark.security

VALUE = "v" * 32


@pytest.fixture
def page() -> Generator[tuple[LoopbackApprovalServer, Recorder, str], None, None]:
    srv = LoopbackApprovalServer(open_browser=lambda url: None)
    rec = Recorder()
    url = srv.start("p1", "summary", VALUE, rec)
    try:
        yield srv, rec, url
    finally:
        srv.close()


def test_post_without_csrf_is_403(page: tuple[LoopbackApprovalServer, Recorder, str]) -> None:
    srv, rec, url = page
    status, _ = request(url, "POST", form={"decision": "approve"})
    assert status == 403
    assert rec.calls == []
    assert srv.is_active("p1")


def test_post_with_wrong_csrf_is_403(page: tuple[LoopbackApprovalServer, Recorder, str]) -> None:
    srv, rec, url = page
    request(url)
    status, _ = request(url, "POST", form={"csrf": "0" * 32, "decision": "approve"})
    assert status == 403
    assert rec.calls == []


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_wrong_path_nonce_is_404(
    page: tuple[LoopbackApprovalServer, Recorder, str], method: str
) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    for bad in ["/", "/" + "0" * 32, split(url)[2] + "x", split(url)[2] + "/"]:
        form = {"csrf": token, "decision": "approve"} if method == "POST" else None
        status, body = request(url, method, path=bad, form=form)
        assert status == 404
        assert split(url)[2].strip("/") not in body
    assert rec.calls == []


@pytest.mark.parametrize(
    "host", ["evil.example:80", "localhost", "127.0.0.1", "127.0.0.1:1", "attacker.test"]
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_wrong_host_is_refused(
    page: tuple[LoopbackApprovalServer, Recorder, str], host: str, method: str
) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    form = {"csrf": token, "decision": "approve"} if method == "POST" else None
    status, body = request(url, method, headers={"Host": host}, form=form)
    assert status == 403
    assert "csrf" not in body
    assert rec.calls == []


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://localhost", ""])
def test_wrong_or_missing_origin_is_refused(
    page: tuple[LoopbackApprovalServer, Recorder, str], origin: str
) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    status, _ = request(
        url, "POST", headers={"Origin": origin}, form={"csrf": token, "decision": "approve"}
    )
    assert status == 403
    assert rec.calls == []


def test_second_decision_is_refused(page: tuple[LoopbackApprovalServer, Recorder, str]) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    assert request(url, "POST", form={"csrf": token, "decision": "approve"})[0] == 200
    try:
        status, _ = request(url, "POST", form={"csrf": token, "decision": "decline"})
    except OSError:
        status = 0  # the listener closed after the first decision
    assert status in (0, 404, 409)
    assert rec.calls == [("p1", "approve", VALUE)]


def test_other_methods_refused(page: tuple[LoopbackApprovalServer, Recorder, str]) -> None:
    _, rec, url = page
    for method in ["PUT", "DELETE", "PATCH"]:
        assert request(url, method)[0] in (403, 405, 501)
    assert rec.calls == []


def test_oversized_body_refused(page: tuple[LoopbackApprovalServer, Recorder, str]) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    status, _ = request(
        url, "POST", form={"csrf": token, "decision": "approve", "pad": "x" * 20000}
    )
    assert status == 413
    assert rec.calls == []


# --- end to end with the real gate ------------------------------------------


@pytest.fixture
def env(tmp_path: Path) -> Generator[tuple[sqlite3.Connection, FakeClock], None, None]:
    conn = connect(tmp_path / "g.db")
    migrate(conn)
    try:
        yield conn, FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    finally:
        conn.close()


class NoElicit:
    def supports_elicitation(self) -> bool:
        return False

    async def elicit(self, message: str) -> str:  # pragma: no cover - never called
        raise AssertionError("elicitation must not be used in oob mode")


def test_oob_end_to_end_pending_then_granted(
    env: tuple[sqlite3.Connection, FakeClock],
    make_proposal_row: Callable[..., str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    conn, clock = env
    opened: list[str] = []
    srv = LoopbackApprovalServer(open_browser=opened.append)
    gate = ConfirmationGate(conn, clock, b"k" * 32, mode="oob", page=srv)
    try:
        pid = make_proposal_row(conn, clock)
        proposal = load_proposal(conn, pid)
        assert proposal is not None
        result = asyncio.run(gate.request_approval(proposal, NoElicit()))
        assert result == "pending"
        url = opened[0]
        nonce = split(url)[2].strip("/")
        assert url not in result and nonce not in result
        assert url in capsys.readouterr().err

        stored = conn.execute(
            "SELECT approval_hash FROM playlist_proposal WHERE proposal_id = ?", (pid,)
        ).fetchone()[0]
        assert re.fullmatch(r"[0-9a-f]{64}", stored)
        assert nonce not in stored

        token = csrf_of(request(url)[1])
        assert request(url, "POST", form={"csrf": token, "decision": "approve"})[0] == 200
        assert asyncio.run(gate.request_approval(proposal, NoElicit())) == "granted"
        gate.verify_and_consume(pid)
        with pytest.raises(ProposalInvalid) as exc:
            gate.verify_and_consume(pid)
        assert url not in str(exc.value) and nonce not in str(exc.value)
    finally:
        srv.close()


def test_oob_expired_proposal_cannot_be_approved(
    env: tuple[sqlite3.Connection, FakeClock],
    make_proposal_row: Callable[..., str],
) -> None:
    conn, clock = env
    opened: list[str] = []
    srv = LoopbackApprovalServer(open_browser=opened.append)
    gate = ConfirmationGate(conn, clock, b"k" * 32, mode="oob", page=srv)
    try:
        pid = make_proposal_row(conn, clock)
        proposal = load_proposal(conn, pid)
        assert proposal is not None
        assert asyncio.run(gate.request_approval(proposal, NoElicit())) == "pending"
        clock.advance(seconds=16 * 60)
        url = opened[0]
        token = csrf_of(request(url)[1])
        assert request(url, "POST", form={"csrf": token, "decision": "approve"})[0] == 409
        state = conn.execute(
            "SELECT approval_state FROM playlist_proposal WHERE proposal_id = ?", (pid,)
        ).fetchone()[0]
        assert state != "granted"
    finally:
        srv.close()


def test_only_gate_writes_approval_state() -> None:
    root = Path(__file__).resolve().parents[2] / "src" / "ytmcp"
    pattern = re.compile(r"approval_state\s*=\s*'(granted|denied|pending|none)'")
    writers = sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if pattern.search(p.read_text(encoding="utf-8"))
    )
    assert writers == ["services/confirmation_gate.py"]
