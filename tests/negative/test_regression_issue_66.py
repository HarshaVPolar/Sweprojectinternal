"""Regression for issue #66: overlapping tool calls must not share the SQLite connection at once.

The MCP SDK runs synchronous tools in worker threads, and all tools share one connection. Five calls
started together failed with sqlite3.InterfaceError or a half-read row (SRS NFR-PERF-4).
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from similar_helpers import FIXTURES, recorded_seed
from ytmcp.config import load_settings
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.server import build_server

pytestmark = pytest.mark.negative

ROUNDS = 5


def _payload(result: Any) -> dict[str, Any]:
    content = result.content if hasattr(result, "content") else result
    return json.loads(content[1].text)  # type: ignore[no-any-return]


def test_regression_issue_66_five_concurrent_tool_calls_all_succeed(tmp_path: Path) -> None:
    settings = load_settings(env={"YTMCP_DATA_DIR": str(tmp_path)})
    server = build_server(settings, provider=FixtureYouTubeProvider(FIXTURES))
    seed = recorded_seed()
    calls = [
        ("find_similar_videos", {"video": seed, "limit": 10}),
        ("find_similar_videos", {"video": seed, "limit": 5}),
        ("summarise_video", {"video": seed}),
        ("get_quota_status", {}),
        ("get_auth_status", {}),
    ]

    async def one_round() -> list[dict[str, Any]]:
        results = await asyncio.wait_for(
            asyncio.gather(*(server.call_tool(name, args) for name, args in calls)),
            timeout=60,
        )
        return [_payload(r) for r in results]

    for _ in range(ROUNDS):
        payloads = asyncio.run(one_round())
        failed = [
            (name, p.get("error"))
            for (name, _), p in zip(calls, payloads, strict=True)
            if not p["ok"]
        ]
        assert not failed, failed
