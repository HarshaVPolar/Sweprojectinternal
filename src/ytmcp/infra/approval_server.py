"""Loopback approval page for the out-of-band approval mode (B22, ADR-004, SEC-5).

One listener per proposal on 127.0.0.1 with a random port and a random 128-bit
path nonce. The page shows the server-built summary with Approve and Decline
buttons protected by a per-page CSRF value, checks Host and Origin, and accepts
exactly one decision. The decision goes to the gate through the injected
callback, so this module never imports services.
"""

import hmac
import html
import secrets
import threading
import urllib.parse
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOOPBACK_HOST = "127.0.0.1"
MAX_BODY_BYTES = 4096
# A refused request's unread body is read and dropped before the reply, up to this many bytes and
# for at most this long: closing with unread data resets the socket and can lose the reply (#67).
DRAIN_LIMIT_BYTES = 65536
DRAIN_TIMEOUT_S = 2.0
_DECISIONS = ("approve", "decline")

Decide = Callable[[str, str, str], bool]


class _Page:
    """State of one approval page; guarded by its own lock."""

    def __init__(self, proposal_id: str, summary: str, value: str, decide: Decide) -> None:
        self.proposal_id = proposal_id
        self.summary = summary
        self.value = value
        self.decide = decide
        self.nonce = secrets.token_hex(16)
        self.csrf = secrets.token_hex(16)
        self.decided = False
        self.lock = threading.Lock()
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        assert self.httpd is not None
        return int(self.httpd.server_address[1])

    def shutdown(self) -> None:
        httpd, thread = self.httpd, self.thread
        if httpd is None:
            return
        httpd.shutdown()
        httpd.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)


def _render(summary: str, csrf: str) -> str:
    text = html.escape(summary)
    forms = "".join(
        f'<form method="post"><input type="hidden" name="csrf" value="{csrf}">'
        f'<button type="submit" name="decision" value="{d}">{d.capitalize()}</button></form>'
        for d in _DECISIONS
    )
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>ytmcp approval</title>"
        "</head><body><h1>Approve this playlist?</h1>"
        f"<p>{text}</p>{forms}</body></html>"
    )


class _PageServer(ThreadingHTTPServer):
    """HTTP server that carries its page and the decision hook."""

    daemon_threads = True

    def __init__(self, page: _Page, on_decided: Callable[[], None]) -> None:
        self.page = page
        self.on_decided = on_decided
        super().__init__((LOOPBACK_HOST, 0), _Handler)


class _Handler(BaseHTTPRequestHandler):
    server_version = "ytmcp"
    sys_version = ""
    server: _PageServer

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Silence access logs: the request path contains the nonce."""

    def _send(self, status: int, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; form-action 'self'")
        # same-origin, not no-referrer: under no-referrer browsers send Origin: null on the
        # page's own form POST, which the Origin check refuses (#68). The address with its nonce
        # is still never sent to another site.
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(data)

    def _origin(self) -> str:
        return f"{LOOPBACK_HOST}:{self.server.page.port}"

    def _discard_body(self) -> None:
        """Read and drop the unread request body, bounded, so the refusal reaches the client."""
        try:
            remaining = min(max(int(self.headers.get("Content-Length", "0")), 0), DRAIN_LIMIT_BYTES)
        except ValueError:
            return
        self.connection.settimeout(DRAIN_TIMEOUT_S)
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 8192))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass

    def _checked(self) -> bool:
        """Host check (DNS rebinding) first, then the path nonce."""
        if self.headers.get("Host") != self._origin():
            self._discard_body()
            self._send(403, "<p>Forbidden.</p>")
            return False
        expected = f"/{self.server.page.nonce}".encode()
        if not hmac.compare_digest(self.path.encode(), expected):
            self._discard_body()
            self._send(404, "<p>Not found.</p>")
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        page = self.server.page
        if not self._checked():
            return
        if page.decided:
            self._send(409, "<p>A decision was already made.</p>")
            return
        self._send(200, _render(page.summary, page.csrf))

    def _read_form(self) -> dict[str, list[str]] | None:
        """Return the parsed form, or None after answering 403 or 413."""
        if self.headers.get("Origin") != f"http://{self._origin()}":
            self._discard_body()
            self._send(403, "<p>Forbidden.</p>")
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            self.close_connection = True
            self._discard_body()
            self._send(413, "<p>Request too large.</p>")
            return None
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        csrf = form.get("csrf", [""])[0]
        if not hmac.compare_digest(csrf.encode(), self.server.page.csrf.encode()):
            self._send(403, "<p>Forbidden.</p>")
            return None
        return form

    def do_POST(self) -> None:  # noqa: N802
        page = self.server.page
        if not self._checked():
            return
        form = self._read_form()
        if form is None:
            return
        decision = form.get("decision", [""])[0]
        if decision not in _DECISIONS:
            self._send(400, "<p>Unknown decision.</p>")
            return
        with page.lock:
            already = page.decided
            page.decided = True
        if already:
            self._send(409, "<p>A decision was already made.</p>")
            return
        try:
            ok = page.decide(page.proposal_id, decision, page.value)
        except Exception:
            ok = False
        if ok:
            self._send(200, f"<p>Decision recorded: {decision}. You can close this page.</p>")
        else:
            self._send(409, "<p>Decision not recorded; the proposal is no longer valid.</p>")
        self.server.on_decided()


class LoopbackApprovalServer:
    """ApprovalPage implementation backed by one loopback listener per proposal."""

    def __init__(self, open_browser: Callable[[str], object] | None = webbrowser.open) -> None:
        self._open_browser = open_browser
        self._pages: dict[str, _Page] = {}
        self._lock = threading.Lock()

    def start(self, proposal_id: str, summary: str, value: str, decide: Decide) -> str:
        """Start a page for proposal_id (replacing any old one) and return its URL."""
        self.stop(proposal_id)
        page = _Page(proposal_id, summary, value, decide)

        def on_decided() -> None:
            threading.Thread(target=self._retire, args=(page,), daemon=True).start()

        page.httpd = _PageServer(page, on_decided)
        page.thread = threading.Thread(
            target=page.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        page.thread.start()
        with self._lock:
            self._pages[proposal_id] = page
        url = f"http://{LOOPBACK_HOST}:{page.port}/{page.nonce}"
        if self._open_browser is not None:
            try:
                self._open_browser(url)
            except Exception:  # noqa: S110 - the URL is also printed on stderr by the gate
                pass
        return url

    def _retire(self, page: _Page) -> None:
        with self._lock:
            if self._pages.get(page.proposal_id) is page:
                del self._pages[page.proposal_id]
        page.shutdown()

    def stop(self, proposal_id: str) -> None:
        """Stop the page for proposal_id; unknown ids are ignored."""
        with self._lock:
            page = self._pages.pop(proposal_id, None)
        if page is not None:
            page.shutdown()

    def is_active(self, proposal_id: str) -> bool:
        """True while a page is listening and has not received a decision."""
        with self._lock:
            page = self._pages.get(proposal_id)
        return page is not None and not page.decided

    def bound_address(self, proposal_id: str) -> tuple[str, int]:
        """Return the (host, port) the page for proposal_id is bound to."""
        with self._lock:
            page = self._pages[proposal_id]
        assert page.httpd is not None
        return str(page.httpd.server_address[0]), page.port

    def close(self) -> None:
        """Stop every page."""
        with self._lock:
            ids = list(self._pages)
        for pid in ids:
            self.stop(pid)


__all__ = ["LOOPBACK_HOST", "MAX_BODY_BYTES", "LoopbackApprovalServer"]
