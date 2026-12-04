"""A basic browser front end for ytmcp.

It starts ytmcp over stdio as an ordinary MCP client would, and serves a page on
127.0.0.1 that lists the tools, builds a form from each tool's input schema and
shows the result. Nothing here bypasses the server: quota, validation and the
approval page all work as they do for Claude Desktop.

    python scripts/web_ui.py              # fixture mode, http://127.0.0.1:8765
    python scripts/web_ui.py --live       # real YouTube (needs the sign-in)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PAGE = Path(__file__).with_name("web_ui.html")
MAX_BODY = 64 * 1024


class Bridge:
    """Holds one MCP session on a background event loop."""

    def __init__(self, env: dict[str, str]) -> None:
        self._env = env
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._session: ClientSession | None = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)

    def start(self, timeout: float = 30.0) -> None:
        self._thread.start()
        asyncio.run_coroutine_threadsafe(self._main(), self._loop)
        if not self._ready.wait(timeout):
            raise RuntimeError("ytmcp did not start in time")
        if self._error is not None:
            raise RuntimeError(f"ytmcp failed to start: {self._error}")

    async def _main(self) -> None:
        params = StdioServerParameters(command=sys.executable, args=["-m", "ytmcp"], env=self._env)
        self._stop = asyncio.Event()
        try:
            async with contextlib.AsyncExitStack() as stack:
                read, write = await stack.enter_async_context(stdio_client(params))
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                self._session = session
                self._ready.set()
                await self._stop.wait()
        except BaseException as exc:  # reported to start()
            self._error = exc
            self._ready.set()

    def run(self, coro_factory: Any, timeout: float = 120.0) -> Any:
        if self._session is None:
            raise RuntimeError("not connected")
        future = asyncio.run_coroutine_threadsafe(coro_factory(self._session), self._loop)
        return future.result(timeout)

    def tools(self) -> list[dict[str, Any]]:
        result = self.run(lambda s: s.list_tools())
        return [
            {"name": t.name, "description": t.description or "", "schema": t.input_schema}
            for t in result.tools
        ]

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self.run(lambda s: s.call_tool(name, arguments))
        texts = [c.text for c in result.content if getattr(c, "type", "") == "text"]
        payload: Any = result.structured_content
        if payload is None:
            # ytmcp sends a readable line, then the JSON result: show the JSON.
            for text in reversed(texts):
                try:
                    payload = json.loads(text)
                    break
                except ValueError:
                    continue
            else:
                payload = texts
        return {"isError": bool(result.is_error), "result": payload}

    def close(self) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)


def parse_call(content_type: str, raw: bytes | None) -> tuple[Any, Any]:
    """Return (tool, arguments), or (HTTP status, error message)."""
    if content_type.split(";")[0].strip() != "application/json":
        return 415, "JSON only"
    if raw is None:
        return 413, "too large"
    try:
        body = json.loads(raw or b"{}")
        name = body["tool"]
        args = body.get("arguments") or {}
    except (ValueError, KeyError, TypeError, AttributeError):
        return 400, "expected {tool, arguments}"
    if not isinstance(name, str) or not isinstance(args, dict):
        return 400, "expected {tool, arguments}"
    return name, args


class Handler(BaseHTTPRequestHandler):
    bridge: Bridge
    host_header: str

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: Any) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def _host_ok(self) -> bool:
        # Refuse DNS-rebinding: only our own host:port is accepted.
        return self.headers.get("Host") == self.host_header

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        if self.path == "/":
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/tools":
            try:
                return self._json(200, self.bridge.tools())
            except Exception as exc:
                return self._json(502, {"error": str(exc)})
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        if self.path != "/api/call":
            return self._json(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        parsed = parse_call(
            self.headers.get("Content-Type", ""),
            self.rfile.read(length) if length <= MAX_BODY else None,
        )
        if isinstance(parsed[0], int):
            return self._json(parsed[0], {"error": parsed[1]})
        name, args = parsed
        try:
            self._json(200, self.bridge.call(name, args))
        except Exception as exc:
            self._json(502, {"error": str(exc)})


def make_handler(bridge: Bridge, host_header: str) -> type[BaseHTTPRequestHandler]:
    return type("BoundHandler", (Handler,), {"bridge": bridge, "host_header": host_header})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--live", action="store_true", help="use real YouTube")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    env = dict(os.environ)
    env["YTMCP_PROVIDER"] = "live" if args.live else env.get("YTMCP_PROVIDER", "fixture")
    if not args.live and env["YTMCP_PROVIDER"] == "live":
        env["YTMCP_PROVIDER"] = "fixture"

    bridge = Bridge(env)
    bridge.start()
    host_header = f"127.0.0.1:{args.port}"
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(bridge, host_header))
    url = f"http://{host_header}/"
    print(f"ytmcp web UI ({env['YTMCP_PROVIDER']} mode): {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        bridge.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
