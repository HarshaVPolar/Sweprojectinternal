"""Unit tests for the loopback approval page (B22 part 2, SEC-5, ADR-004)."""

import re
import socket
from collections.abc import Callable, Generator

import pytest

from loopback_helpers import Recorder, csrf_of, request, split
from ytmcp.infra.approval_server import LoopbackApprovalServer

pytestmark = pytest.mark.unit

SUMMARY = "Create playlist 'Linear algebra (curated)': 4 videos, 1h 10m, private."


@pytest.fixture
def server() -> Generator[tuple[LoopbackApprovalServer, list[str]], None, None]:
    """Return a server whose browser opener only records URLs."""
    opened: list[str] = []
    srv = LoopbackApprovalServer(open_browser=opened.append)
    try:
        yield srv, opened
    finally:
        srv.close()


def start(
    srv: LoopbackApprovalServer,
    decide: Callable[[str, str, str], bool],
    pid: str = "p1",
    summary: str = SUMMARY,
) -> str:
    return srv.start(pid, summary, "v" * 32, decide)


def test_url_shape_and_loopback_bind(server: tuple[LoopbackApprovalServer, list[str]]) -> None:
    srv, opened = server
    url1 = start(srv, Recorder(), "p1")
    url2 = start(srv, Recorder(), "p2")
    host, port, path = split(url1)
    assert host == "127.0.0.1"
    assert port > 0
    assert re.fullmatch(r"/[0-9a-f]{32}", path)
    assert url1 != url2
    assert split(url1)[2] != split(url2)[2]
    assert srv.bound_address("p1") == ("127.0.0.1", port)
    assert opened == [url1, url2]


def test_browser_failure_does_not_block_start() -> None:
    def boom(url: str) -> None:
        raise OSError("no browser")

    srv = LoopbackApprovalServer(open_browser=boom)
    try:
        url = srv.start("p1", SUMMARY, "v" * 32, Recorder())
        assert srv.is_active("p1")
        assert request(url)[0] == 200
    finally:
        srv.close()


def test_page_shows_escaped_summary_and_buttons(
    server: tuple[LoopbackApprovalServer, list[str]],
) -> None:
    srv, _ = server
    url = start(srv, Recorder(), summary="Title <script>alert(1)</script> & more")
    status, html = request(url)
    assert status == 200
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert "Approve" in html and "Decline" in html
    assert len(csrf_of(html)) == 32
    assert "v" * 32 not in html  # the approval value is never sent to the browser


def test_csrf_differs_per_page(server: tuple[LoopbackApprovalServer, list[str]]) -> None:
    srv, _ = server
    a = csrf_of(request(start(srv, Recorder(), "p1"))[1])
    b = csrf_of(request(start(srv, Recorder(), "p2"))[1])
    assert a != b


@pytest.mark.parametrize("decision", ["approve", "decline"])
def test_valid_post_passes_decision(
    server: tuple[LoopbackApprovalServer, list[str]], decision: str
) -> None:
    srv, _ = server
    rec = Recorder()
    url = start(srv, rec)
    token = csrf_of(request(url)[1])
    status, _ = request(url, "POST", form={"csrf": token, "decision": decision})
    assert status == 200
    assert rec.calls == [("p1", decision, "v" * 32)]
    assert not srv.is_active("p1")


def test_unknown_decision_rejected(server: tuple[LoopbackApprovalServer, list[str]]) -> None:
    srv, _ = server
    rec = Recorder()
    url = start(srv, rec)
    token = csrf_of(request(url)[1])
    status, _ = request(url, "POST", form={"csrf": token, "decision": "maybe"})
    assert status == 400
    assert rec.calls == []
    assert srv.is_active("p1")


def test_gate_refusal_reported(server: tuple[LoopbackApprovalServer, list[str]]) -> None:
    srv, _ = server
    rec = Recorder(result=False)
    url = start(srv, rec)
    token = csrf_of(request(url)[1])
    status, html = request(url, "POST", form={"csrf": token, "decision": "approve"})
    assert status == 409
    assert "not recorded" in html.lower()
    assert len(rec.calls) == 1


def test_stop_closes_listener(server: tuple[LoopbackApprovalServer, list[str]]) -> None:
    srv, _ = server
    url = start(srv, Recorder())
    _, port, _ = split(url)
    assert srv.is_active("p1")
    srv.stop("p1")
    assert not srv.is_active("p1")
    srv.stop("p1")  # idempotent
    srv.stop("unknown")
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        pass


def test_restart_replaces_previous_page(server: tuple[LoopbackApprovalServer, list[str]]) -> None:
    srv, _ = server
    old = start(srv, Recorder())
    new = start(srv, Recorder())
    assert old != new
    assert srv.is_active("p1")
    assert request(new)[0] == 200
    with pytest.raises(OSError):
        request(old)


def test_close_stops_all(server: tuple[LoopbackApprovalServer, list[str]]) -> None:
    srv, _ = server
    start(srv, Recorder(), "p1")
    start(srv, Recorder(), "p2")
    srv.close()
    assert not srv.is_active("p1")
    assert not srv.is_active("p2")


def test_satisfies_gate_protocol() -> None:
    from ytmcp.services.confirmation_gate import ApprovalPage

    page: ApprovalPage = LoopbackApprovalServer(open_browser=lambda url: None)
    assert not page.is_active("none")
