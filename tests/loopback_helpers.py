"""Shared HTTP helpers for loopback approval page tests (B22)."""

import http.client
import re
import threading
import urllib.parse


class Recorder:
    """Decision callback that records calls and returns a configured result."""

    def __init__(self, result: bool = True) -> None:
        self.result = result
        self.calls: list[tuple[str, str, str]] = []
        self.lock = threading.Lock()

    def __call__(self, proposal_id: str, decision: str, value: str) -> bool:
        with self.lock:
            self.calls.append((proposal_id, decision, value))
        return self.result


def split(url: str) -> tuple[str, int, str]:
    """Return host, port and path of a page URL."""
    parts = urllib.parse.urlsplit(url)
    assert parts.hostname is not None
    assert parts.port is not None
    return parts.hostname, parts.port, parts.path


def request(
    url: str,
    method: str = "GET",
    *,
    path: str | None = None,
    headers: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Send one request to the page and return status and body text."""
    host, port, page_path = split(url)
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        body = urllib.parse.urlencode(form).encode() if form is not None else None
        hdrs = {"Host": f"{host}:{port}"}
        if method == "POST":
            hdrs["Origin"] = f"http://{host}:{port}"
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        hdrs.update(headers or {})
        conn.request(method, path if path is not None else page_path, body=body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", "replace")
    finally:
        conn.close()


def csrf_of(html: str) -> str:
    """Extract the per-page CSRF value from the page HTML."""
    m = re.search(r'name="csrf" value="([0-9a-f]+)"', html)
    assert m is not None, "page has no CSRF field"
    return m.group(1)
