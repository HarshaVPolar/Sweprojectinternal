"""Regression for issue #67: every refusal of the approval page must reach the client.

The page answered 403 or 413 and closed the socket without reading the request body. Closing with
unread data resets the connection, and on Windows the reset can discard the refusal before the
client reads it (WinError 10053). Repeating the refusals makes the race show up reliably.
"""

from collections.abc import Generator

import pytest

from loopback_helpers import Recorder, csrf_of, request
from ytmcp.infra.approval_server import LoopbackApprovalServer

pytestmark = pytest.mark.security

REPEATS = 40


@pytest.fixture
def page() -> Generator[tuple[LoopbackApprovalServer, Recorder, str], None, None]:
    srv = LoopbackApprovalServer(open_browser=lambda url: None)
    rec = Recorder()
    url = srv.start("p67", "summary", "v" * 32, rec)
    try:
        yield srv, rec, url
    finally:
        srv.close()


def test_regression_issue_67_refusals_always_reach_the_client(
    page: tuple[LoopbackApprovalServer, Recorder, str],
) -> None:
    _, rec, url = page
    token = csrf_of(request(url)[1])
    cases = [
        ({"Origin": "http://evil.example"}, {"csrf": token, "decision": "approve"}, 403),
        ({}, {"csrf": "0" * len(token), "decision": "approve"}, 403),
        ({}, {"csrf": token, "decision": "approve", "pad": "x" * 20000}, 413),
    ]
    statuses = [
        (expected, request(url, "POST", headers=headers, form=form)[0])
        for _ in range(REPEATS)
        for headers, form, expected in cases
    ]
    assert all(got == expected for expected, got in statuses)
    assert rec.calls == []
