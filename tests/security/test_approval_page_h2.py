"""Approval page cases found by mutation testing (H2, issue #20; SRS SEC-5, SEC-6, ADR-004).

Raw sockets, so the tests see every byte the page sends, not only the first response: a refused
request must never be followed by the page (and its CSRF value), malformed requests must get an
answer instead of a crashed handler, and a slow client must not hold the page.
"""

import socket
import threading
import time
import urllib.parse
from collections.abc import Generator

import pytest

from loopback_helpers import Recorder, csrf_of, request, split
from ytmcp.infra.approval_server import DRAIN_TIMEOUT_S, MAX_BODY_BYTES, LoopbackApprovalServer

pytestmark = pytest.mark.security

Page = tuple[LoopbackApprovalServer, Recorder, str]


@pytest.fixture
def page() -> Generator[Page, None, None]:
    srv = LoopbackApprovalServer(open_browser=lambda url: None)
    rec = Recorder()
    url = srv.start("p-h2", "summary", "v" * 32, rec)
    try:
        yield srv, rec, url
    finally:
        srv.close()


def raw(url: str, head: str, body: bytes = b"", *, path: str | None = None) -> bytes:
    """Send one hand-written request and return everything the page sends until it closes."""
    host, port, page_path = split(url)
    target = path if path is not None else page_path
    data = head.replace("{path}", target).replace("{host}", f"{host}:{port}").encode() + body
    with socket.create_connection((host, port), timeout=10) as sock:
        sock.sendall(data)
        chunks = []
        while True:
            try:
                chunk = sock.recv(65536)
            except ConnectionError:
                break
            if not chunk:
                break
            chunks.append(chunk)
    return b"".join(chunks)


def status_of(reply: bytes) -> int:
    return int(reply.split(b" ", 2)[1])


def post_head(length: int | str | None, *, host: str = "{host}", origin: str = "{host}") -> str:
    lines = [
        "POST {path} HTTP/1.1",
        f"Host: {host}",
        f"Origin: http://{origin}",
        "Content-Type: application/x-www-form-urlencoded",
    ]
    if length is not None:
        lines.append(f"Content-Length: {length}")
    return "\r\n".join(lines) + "\r\n\r\n"


def form(**fields: str) -> bytes:
    return urllib.parse.urlencode(fields).encode()


# --- a refusal is the whole answer ------------------------------------------------------


@pytest.mark.parametrize("host", ["evil.example", "localhost:1"])
def test_wrong_host_gets_403_and_never_the_page(page: Page, host: str) -> None:
    _, rec, url = page
    reply = raw(url, f"GET {{path}} HTTP/1.1\r\nHost: {host}\r\n\r\n")
    assert status_of(reply) == 403
    assert b"csrf" not in reply
    assert rec.calls == []


def test_wrong_nonce_gets_404_and_never_the_page(page: Page) -> None:
    _, rec, url = page
    reply = raw(url, "GET {path} HTTP/1.1\r\nHost: {host}\r\n\r\n", path="/" + "0" * 32)
    assert status_of(reply) == 404
    assert b"csrf" not in reply
    assert rec.calls == []


# --- malformed requests get an answer -----------------------------------------------------


def test_post_without_content_length_is_refused_as_forbidden(page: Page) -> None:
    _, rec, url = page
    assert status_of(raw(url, post_head(None))) == 403
    assert rec.calls == []


def test_post_with_empty_body_is_refused_as_forbidden(page: Page) -> None:
    _, rec, url = page
    assert status_of(raw(url, post_head(0))) == 403
    assert rec.calls == []


def test_post_with_a_non_numeric_length_is_too_large(page: Page) -> None:
    _, rec, url = page
    assert status_of(raw(url, post_head("abc"))) == 413
    assert rec.calls == []


def test_a_body_of_exactly_the_limit_is_accepted(page: Page) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    body = form(csrf=token, decision="approve")
    body += b"&pad=" + b"x" * (MAX_BODY_BYTES - len(body) - len(b"&pad="))
    assert len(body) == MAX_BODY_BYTES
    assert status_of(raw(url, post_head(len(body)), body)) == 200
    assert [c[1] for c in rec.calls] == ["approve"]


def test_invalid_utf8_in_the_body_is_tolerated(page: Page) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    body = form(csrf=token, decision="approve") + b"&note=\xff\xfe"
    assert status_of(raw(url, post_head(len(body)), body)) == 200
    assert [c[1] for c in rec.calls] == ["approve"]


def test_a_form_without_a_decision_is_a_bad_request(page: Page) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    body = form(csrf=token)
    assert status_of(raw(url, post_head(len(body)), body)) == 400
    assert rec.calls == []


def test_a_failing_decision_callback_is_reported_as_not_recorded() -> None:
    def broken(proposal_id: str, decision: str, value: str) -> bool:
        raise RuntimeError("database gone")

    srv = LoopbackApprovalServer(open_browser=lambda url: None)
    try:
        url = srv.start("p-h2b", "summary", "v" * 32, broken)
        token = csrf_of(request(url)[1])
        status, body = request(url, "POST", form={"csrf": token, "decision": "approve"})
        assert status == 409
        assert "not recorded" in body
    finally:
        srv.close()


# --- a slow client cannot hold the page --------------------------------------------------


def test_a_client_that_sends_less_than_it_declared_does_not_hold_the_page(page: Page) -> None:
    # Wrong Origin, so the page refuses and drains the body. The client declared 1000 bytes,
    # sends 10 and then waits: the drain must give up after DRAIN_TIMEOUT_S and answer.
    _, rec, url = page
    host, port, path = split(url)
    head = post_head(1000, origin="evil.example").replace("{path}", path)
    head = head.replace("{host}", f"{host}:{port}")
    with socket.create_connection((host, port), timeout=DRAIN_TIMEOUT_S + 10) as sock:
        start = time.monotonic()
        sock.sendall(head.encode() + b"x" * 10)
        reply = sock.recv(65536)
        elapsed = time.monotonic() - start
    assert status_of(reply) == 403
    assert elapsed < DRAIN_TIMEOUT_S + 5
    assert rec.calls == []


# --- after a decision ----------------------------------------------------------------------


def test_a_refusal_without_a_body_is_answered_at_once(page: Page) -> None:
    _, _, url = page
    start = time.monotonic()
    reply = raw(url, "GET {path} HTTP/1.1\r\nHost: evil.example\r\n\r\n")
    assert status_of(reply) == 403
    assert time.monotonic() - start < DRAIN_TIMEOUT_S / 2


def test_a_decision_retires_the_page(page: Page) -> None:
    srv, rec, url = page
    token = csrf_of(request(url)[1])
    assert request(url, "POST", form={"csrf": token, "decision": "approve"})[0] == 200
    assert srv.is_active("p-h2") is False
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            srv.bound_address("p-h2")
        except KeyError:
            break
        time.sleep(0.02)
    else:
        pytest.fail("the decided page was never retired")
    with pytest.raises(OSError):
        request(url)
    assert [c[1] for c in rec.calls] == ["approve"]


def test_requests_while_a_decision_is_being_recorded_get_409() -> None:
    # The page marks itself decided before calling decide, so a second POST (or a GET) that
    # arrives while the first decision is still being recorded is refused with 409.
    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def slow_decide(proposal_id: str, decision: str, value: str) -> bool:
        calls.append(decision)
        entered.set()
        release.wait(timeout=10)
        return True

    srv = LoopbackApprovalServer(open_browser=lambda url: None)
    try:
        url = srv.start("p-h2c", "summary", "v" * 32, slow_decide)
        token = csrf_of(request(url)[1])
        first: list[int] = []
        worker = threading.Thread(
            target=lambda: first.append(
                request(url, "POST", form={"csrf": token, "decision": "approve"})[0]
            )
        )
        worker.start()
        assert entered.wait(timeout=10)
        second = request(url, "POST", form={"csrf": token, "decision": "decline"})
        get = request(url)
        release.set()
        worker.join(timeout=10)
    finally:
        release.set()
        srv.close()
    assert second[0] == 409 and "already" in second[1]
    assert get[0] == 409 and "already" in get[1]
    assert first == [200]
    assert calls == ["approve"]
