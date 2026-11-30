"""Every tool call passes through the RateLimiter over MCP (B30, SEC-11)."""

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

pytestmark = pytest.mark.system


def _calls(tmp_path: Path, n: int, extra_env: dict[str, str]) -> list[dict[str, Any]]:
    async def scenario() -> list[dict[str, Any]]:
        env = {**os.environ, "YTMCP_PROVIDER": "fixture", "YTMCP_DATA_DIR": str(tmp_path)}
        env.update(extra_env)
        params = StdioServerParameters(command=sys.executable, args=["-m", "ytmcp"], env=env)
        out = []
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            for _ in range(n):
                res = await session.call_tool("get_quota_status", {})
                out.append(json.loads(res.content[1].text))  # type: ignore[union-attr]
        return out

    return asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_fourth_call_is_rate_limited_at_three_per_minute(tmp_path: Path) -> None:
    results = _calls(tmp_path, 4, {"YTMCP_LIMITS__RATE_LIMIT_PER_MIN": "3"})
    assert [r["ok"] for r in results] == [True, True, True, False]
    assert results[3]["error"]["code"] == "RATE_LIMITED"
    assert results[3]["quota"]["spent"] == 0


def test_31st_call_is_rate_limited_by_default(tmp_path: Path) -> None:
    results = _calls(tmp_path, 31, {})
    assert all(r["ok"] for r in results[:30])
    assert results[30]["error"]["code"] == "RATE_LIMITED"
