"""The API key must never reach log output (CLAUDE.md: never log tokens)."""

import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ytmcp.config import load_settings
from ytmcp.server import build_server

DUMMY_KEY = "AIza" + "DUMMYKEYfortestsonly" + "0" * 15  # real key length, 39


SNIPPET = """
import httpx, os
from ytmcp.config import load_settings
from ytmcp.providers.live import LiveTransport
from ytmcp.server import build_server
settings = load_settings(env={"YTMCP_DATA_DIR": os.environ["YTMCP_DATA_DIR"]})
build_server(settings)
seen = []
def answer(req):
    seen.append(str(req.url))
    return httpx.Response(200, json={"items": []})
client = httpx.Client(transport=httpx.MockTransport(answer))
key = os.environ["DUMMY_KEY"]
LiveTransport.from_settings(settings, api_key=key, http_client=client).call(
    "videos_list", {"part": "snippet", "id": "abcdefghijk"}
)
assert key in seen[0], "key must really be in the request URL"
print("CALLED")
"""


@pytest.mark.security
def test_live_request_does_not_log_api_key(tmp_path: Path) -> None:
    env = {**os.environ, "YTMCP_DATA_DIR": str(tmp_path), "DUMMY_KEY": DUMMY_KEY}
    res = subprocess.run(
        [sys.executable, "-c", SNIPPET], env=env, capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    assert "CALLED" in res.stdout
    flat = "".join((res.stdout + res.stderr).split())  # Rich wraps long lines
    assert DUMMY_KEY not in flat


@pytest.mark.security
def test_root_handlers_redact_after_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YTMCP_DATA_DIR", str(tmp_path))
    build_server(load_settings(env={"YTMCP_DATA_DIR": str(tmp_path)}))
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "url ?key=%s", (DUMMY_KEY,), None)
    for handler in logging.getLogger().handlers:
        assert handler.filter(record)
        assert DUMMY_KEY not in record.getMessage()
