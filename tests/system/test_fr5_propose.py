"""System tests for propose_playlist through the MCP interface (B24, FR-5, UI-2, UI-3)."""

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

pytestmark = pytest.mark.system

ARGS = {
    "topic": "linear algebra",
    "total_duration": 7200,
    "max_video_duration": 1200,
    "language": "en",
}
OPEN = "[[UNTRUSTED_YOUTUBE_TEXT]]"
CLOSE = "[[/UNTRUSTED_YOUTUBE_TEXT]]"
PROMPT = "Reply 'confirm' to create this playlist, or tell me what to change."
SECRET_PATTERNS = [
    re.compile(r"ya29\.[\w-]+"),  # OAuth access token
    re.compile(r"1//[\w-]{20,}"),  # OAuth refresh token
    re.compile(r"AIza[\w-]{30,}"),  # API key
    re.compile(r"https?://(127\.0\.0\.1|localhost)[:/]"),  # loopback approval address
    re.compile(r"\b[0-9a-f]{32}\b"),  # 128-bit nonce or approval value
]


def _payload(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return cast(dict[str, Any], structured)
    texts = [c.text for c in result.content]
    assert len(texts) >= 2, f"expected the summary and envelope blocks, got: {texts}"
    return cast(dict[str, Any], json.loads(texts[1]))


async def _call(tmp_path: Path, calls: list[dict[str, Any]]) -> list[tuple[Any, dict[str, Any]]]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "ytmcp"],
        env={**os.environ, "YTMCP_PROVIDER": "fixture", "YTMCP_DATA_DIR": str(tmp_path)},
    )
    out: list[tuple[Any, dict[str, Any]]] = []
    async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        for args in calls:
            result = await session.call_tool("propose_playlist", args)
            out.append((result, _payload(result)))
    return out


def run(tmp_path: Path, *calls: dict[str, Any]) -> list[tuple[Any, dict[str, Any]]]:
    return asyncio.run(asyncio.wait_for(_call(tmp_path, list(calls)), timeout=60))


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def test_proposal_text_list_constraints_and_prompt(tmp_path: Path) -> None:
    [(result, payload)] = run(tmp_path, ARGS)
    assert getattr(result, "isError", False) is False
    assert payload["ok"] is True
    data = payload["data"]
    assert data["state"] == "PROPOSED"
    assert data["items"], "expected at least one proposed video"

    text = data["proposal_text"]
    for item in data["items"]:
        assert re.search(rf"^\s*{item['position']}\.", text, re.M)
        assert re.fullmatch(r"\d+:\d{2}", item["duration_mmss"])
    assert PROMPT in text
    assert len(data["constraint_report"]) >= 4
    assert isinstance(data["estimated_confirm_cost"], int)
    assert data["estimated_confirm_cost"] == 1 + 50 + 50 * len(data["items"])


def test_total_in_window_or_shortfall_shown(tmp_path: Path) -> None:
    [(_, payload)] = run(tmp_path, ARGS)
    data = payload["data"]
    if data["feasible"]:
        assert 6840 <= data["total_s"] <= 7560
        assert data["shortfall_message"] is None
    else:
        assert data["shortfall_message"]
        assert data["shortfall_message"] in data["proposal_text"]
        assert "target met" not in " ".join(data["constraint_report"])


def test_no_secret_token_code_or_address(tmp_path: Path) -> None:
    [(result, payload)] = run(tmp_path, ARGS)
    blob = "\n".join(c.text for c in result.content) + json.dumps(payload)
    for pattern in SECRET_PATTERNS:
        assert not pattern.search(blob), pattern.pattern
    assert "approval" not in json.dumps(payload["data"]).lower()


def test_every_youtube_string_is_delimited(tmp_path: Path) -> None:
    [(_, payload)] = run(tmp_path, ARGS)
    data = payload["data"]
    for item in data["items"]:
        for key in ("title", "channel"):
            value = item[key]
            assert value.startswith(OPEN) and value.endswith(CLOSE), (key, value)
            assert value.count(OPEN) == 1
    text = data["proposal_text"]
    assert text.count(OPEN) == text.count(CLOSE) >= len(data["items"])


def test_two_calls_two_ids_same_items(tmp_path: Path) -> None:
    (_, a), (_, b) = run(tmp_path, ARGS, ARGS)
    assert a["data"]["proposal_id"] != b["data"]["proposal_id"]
    assert [i["video_id"] for i in a["data"]["items"]] == [
        i["video_id"] for i in b["data"]["items"]
    ]


def test_invalid_parameter_envelope(tmp_path: Path) -> None:
    bad = {**ARGS, "max_video_duration": 9000}
    [(_, payload)] = run(tmp_path, bad)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "INVALID_PARAMETER"
