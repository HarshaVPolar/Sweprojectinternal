"""scripts/web_ui.py: the browser front end talks to ytmcp as a normal MCP client."""

import importlib.util
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("web_ui_test", ROOT / "scripts" / "web_ui.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["web_ui_test"] = module
    spec.loader.exec_module(module)
    return module


web_ui = _load()


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Any:
    env = dict(os.environ)
    env["YTMCP_PROVIDER"] = "fixture"
    env["YTMCP_DATA_DIR"] = str(tmp_path_factory.mktemp("webui"))
    bridge = web_ui.Bridge(env)
    bridge.start()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web_ui.make_handler(bridge, ""))
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = web_ui.make_handler(bridge, f"127.0.0.1:{port}")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    bridge.close()


def _get(url: str, **headers: str) -> tuple[int, Any]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_page_and_tool_list(base: str) -> None:
    status, page = _get(base + "/")
    assert status == 200 and b"ytmcp" in page
    status, body = _get(base + "/api/tools")
    names = {t["name"] for t in json.loads(body)}
    assert status == 200 and len(names) == 9 and "summarise_video" in names


def test_call_returns_the_json_result(base: str) -> None:
    req = urllib.request.Request(
        base + "/api/call",
        data=json.dumps({"tool": "get_quota_status", "arguments": {}}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read())
    assert data["isError"] is False and isinstance(data["result"], dict)


def test_foreign_host_and_bad_requests_are_refused(base: str) -> None:
    assert _get(base + "/", Host="evil.example")[0] == 403
    req = urllib.request.Request(
        base + "/api/call", data=b"x", headers={"Content-Type": "text/plain"}
    )
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req, timeout=10)
    assert err.value.code == 415
