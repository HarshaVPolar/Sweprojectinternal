"""Regression for issue #68: a real browser must be able to approve on the loopback page.

The page sent `Referrer-Policy: no-referrer`. Under that policy browsers send `Origin: null` on
the page's own form POST, and the page's Origin check (SEC-5) refused it: every approval in a real
browser answered 403. CI has no browser, so this test derives the Origin header from the page's
policy exactly as the Fetch standard tells a browser to ("append a request Origin header"), then
submits the form with it.
"""

import http.client
from collections.abc import Generator

import pytest

from loopback_helpers import Recorder, csrf_of, request, split
from ytmcp.infra.approval_server import LoopbackApprovalServer

pytestmark = pytest.mark.security


def browser_origin_for_same_origin_post(referrer_policy: str, page_origin: str) -> str:
    """The Origin a browser sends on a same-origin form POST under the given referrer policy.

    Fetch standard: for a POST, "no-referrer" serialises the origin as `null`; "no-referrer-when-
    downgrade", "strict-origin" and "strict-origin-when-cross-origin" send it unless going from
    https to http; "same-origin" sends it for same-origin requests; every other policy sends it.
    """
    policy = referrer_policy.split(",")[-1].strip().lower()
    return "null" if policy == "no-referrer" else page_origin


@pytest.fixture
def page() -> Generator[tuple[LoopbackApprovalServer, Recorder, str], None, None]:
    srv = LoopbackApprovalServer(open_browser=lambda url: None)
    rec = Recorder()
    url = srv.start("p68", "summary", "v" * 32, rec)
    try:
        yield srv, rec, url
    finally:
        srv.close()


def test_regression_issue_68_a_browser_approval_is_recorded(
    page: tuple[LoopbackApprovalServer, Recorder, str],
) -> None:
    _, rec, url = page
    host, port, path = split(url)
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", path, headers={"Host": f"{host}:{port}"})
        resp = conn.getresponse()
        policy = resp.getheader("Referrer-Policy") or ""
        token = csrf_of(resp.read().decode())
    finally:
        conn.close()

    origin = browser_origin_for_same_origin_post(policy, f"http://{host}:{port}")
    status, body = request(
        url, "POST", headers={"Origin": origin}, form={"csrf": token, "decision": "approve"}
    )
    assert status == 200, f"policy {policy!r} makes a browser send Origin {origin!r}"
    assert "Decision recorded: approve" in body
    assert [c[1] for c in rec.calls] == ["approve"]


def test_regression_issue_68_the_page_address_never_leaves_the_page(
    page: tuple[LoopbackApprovalServer, Recorder, str],
) -> None:
    # The URL carries the nonce, so it must never reach another site through a Referer header.
    _, _, url = page
    host, port, path = split(url)
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", path, headers={"Host": f"{host}:{port}"})
        policy = (conn.getresponse().getheader("Referrer-Policy") or "").lower()
    finally:
        conn.close()
    assert policy in ("same-origin", "no-referrer")
