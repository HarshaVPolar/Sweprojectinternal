"""System tests for playlist confirmation (B25, FR-5.9 to FR-5.11, FR-5.13, FR-5.14)."""

import asyncio
import json
import os
import re
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client

from confirm_helpers import EIGHT, ConfirmEnv, FakeCtx, MakeRow, confirm
from loopback_helpers import csrf_of, request
from ytmcp.errors import ApprovalPending, ProposalInvalid, QuotaBudgetExceeded
from ytmcp.infra.approval_server import LoopbackApprovalServer
from ytmcp.models import ProposalState

pytestmark = pytest.mark.system


@pytest.fixture
def env(tmp_path: Path, tmp_fixture_dir: Path) -> Generator[ConfirmEnv, None, None]:
    e = ConfirmEnv(tmp_path, tmp_fixture_dir)
    try:
        yield e
    finally:
        e.close()


# --- service level, real gate ------------------------------------------------------


def test_happy_path_creates_playlist(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service()
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    ctx = FakeCtx(["accept"])
    result = confirm(svc, pid, ctx)

    assert result.state is ProposalState.CREATED
    assert result.items_added == 8
    assert result.items_missing == 0
    assert result.playlist_id is not None
    assert result.playlist_url == f"https://www.youtube.com/playlist?list={result.playlist_id}"
    assert env.state(pid) == "CREATED"
    assert env.events(pid) == ["confirm", "create"]

    assert env.provider is not None
    assert [v for _, v in env.provider.added_items] == EIGHT
    [created] = env.provider.created_playlists
    assert created["title"] == "linear algebra (curated)"
    assert created["visibility"] == "private"
    assert len(ctx.messages) == 1
    stored = env.conn.execute(
        "SELECT playlist_id FROM playlist_proposal WHERE proposal_id = ?", (pid,)
    ).fetchone()[0]
    assert stored == result.playlist_id
    added = env.conn.execute(
        "SELECT COUNT(*) FROM proposal_item WHERE proposal_id = ? AND added_ok = 1", (pid,)
    ).fetchone()[0]
    assert added == 8


def test_decline_rejects_without_writes(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service()
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    with pytest.raises(ProposalInvalid) as exc:
        confirm(svc, pid, FakeCtx(["decline"]))
    assert "declined" in str(exc.value).lower()
    assert env.state(pid) == "REJECTED"
    assert env.provider is not None
    assert env.provider.created_playlists == []
    assert env.provider.added_items == []


def test_oob_pending_then_success(
    env: ConfirmEnv, make_proposal_row: MakeRow, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: list[str] = []
    page = LoopbackApprovalServer(open_browser=opened.append)
    try:
        svc = env.service(mode="oob", page=page)
        pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
        ctx = FakeCtx(supports=False)
        with pytest.raises(ApprovalPending) as exc:
            confirm(svc, pid, ctx)
        url = opened[0]
        nonce = url.rsplit("/", 1)[1]
        assert url not in str(exc.value) and nonce not in str(exc.value)
        assert env.provider is not None and env.provider.created_playlists == []
        capsys.readouterr()

        token = csrf_of(request(url)[1])
        assert request(url, "POST", form={"csrf": token, "decision": "approve"})[0] == 200
        result = confirm(svc, pid, ctx)
        assert result.state is ProposalState.CREATED
        assert result.items_added == 8
        out = capsys.readouterr()
        assert nonce not in result.model_dump_json() and nonce not in out.out
    finally:
        page.close()


def test_expired_proposal_is_invalid(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service()
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    env.clock.advance(seconds=15 * 60 + 1)
    with pytest.raises(ProposalInvalid):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert env.provider is not None and env.provider.created_playlists == []


def test_altered_items_are_invalid(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service()
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    env.conn.execute(
        "UPDATE proposal_item SET video_id = 'evil0000001' WHERE proposal_id = ? AND pos = 3",
        (pid,),
    )
    with pytest.raises(ProposalInvalid):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert env.provider is not None and env.provider.created_playlists == []


def test_unknown_or_used_proposal_is_invalid(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service()
    with pytest.raises(ProposalInvalid):
        confirm(svc, "00000000-0000-4000-8000-000000000000", FakeCtx(["accept"]))
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    confirm(svc, pid, FakeCtx(["accept"]))
    with pytest.raises(ProposalInvalid):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert env.provider is not None and len(env.provider.created_playlists) == 1


def test_over_budget_raises_before_writes(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    svc = env.service(env={"YTMCP_QUOTA__MACHINE_DAILY_BUDGET": "100"})
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT)
    with pytest.raises(QuotaBudgetExceeded):
        confirm(svc, pid, FakeCtx(["accept"]))
    assert env.provider is not None
    assert env.provider.created_playlists == []
    assert env.provider.added_items == []


def test_custom_title_and_visibility(env: ConfirmEnv, make_proposal_row: MakeRow) -> None:
    from ytmcp.models import PlaylistRequest

    req = PlaylistRequest(
        topic="linear algebra",
        total_duration_s=7200,
        max_video_duration_s=1200,
        language="en",
        title="My algebra",
        visibility="unlisted",
    )
    svc = env.service()
    pid = make_proposal_row(env.conn, env.clock, video_ids=EIGHT, request=req)
    confirm(svc, pid, FakeCtx(["accept"]))
    assert env.provider is not None
    [created] = env.provider.created_playlists
    assert created["title"] == "My algebra"
    assert created["visibility"] == "unlisted"


# --- through the MCP interface -------------------------------------------------------

ARGS = {
    "topic": "linear algebra",
    "total_duration": 7200,
    "max_video_duration": 1200,
    "language": "en",
}
ADDRESS = re.compile(r"https?://(127\.0\.0\.1|localhost)|\b[0-9a-f]{32}\b")


def _payload(result: Any) -> dict[str, Any]:
    texts = [c.text for c in result.content]
    assert len(texts) >= 2, f"expected the summary and envelope blocks, got: {texts}"
    return cast(dict[str, Any], json.loads(texts[1]))


def _mcp(
    tmp_path: Path, answer: str | None, extra_env: dict[str, str] | None = None
) -> tuple[dict[str, Any], dict[str, Any], str]:
    async def on_elicit(context: Any, params: Any) -> types.ElicitResult:
        assert answer is not None
        content = {"approve": True} if answer == "accept" else None
        return types.ElicitResult(action=answer, content=content)

    async def scenario() -> tuple[dict[str, Any], dict[str, Any], str]:
        server_env = {
            **os.environ,
            "YTMCP_PROVIDER": "fixture",
            "YTMCP_DATA_DIR": str(tmp_path),
            "BROWSER": "true",  # never open a real browser from a test
            **(extra_env or {}),
        }
        params = StdioServerParameters(command=sys.executable, args=["-m", "ytmcp"], env=server_env)
        callback = on_elicit if answer is not None else None
        async with (
            stdio_client(params) as (r, w),
            ClientSession(r, w, elicitation_callback=callback) as session,
        ):
            await session.initialize()
            proposed = _payload(await session.call_tool("propose_playlist", ARGS))
            pid = proposed["data"]["proposal_id"]
            raw = await session.call_tool("confirm_playlist", {"proposal_id": pid})
            blob = "\n".join(c.text for c in raw.content)
            return proposed, _payload(raw), blob

    return asyncio.run(asyncio.wait_for(scenario(), timeout=90))


def test_mcp_confirm_with_elicitation_accept(tmp_path: Path) -> None:
    proposed, payload, _ = _mcp(tmp_path, "accept")
    assert payload["ok"] is True
    data = payload["data"]
    assert data["state"] == "CREATED"
    assert data["items_added"] == len(proposed["data"]["items"])
    assert data["items_missing"] == 0
    assert data["playlist_url"].startswith("https://www.youtube.com/playlist?list=")


def test_mcp_confirm_with_elicitation_decline(tmp_path: Path) -> None:
    _, payload, _ = _mcp(tmp_path, "decline")
    assert payload["ok"] is False
    assert payload["error"]["code"] == "PROPOSAL_INVALID"


def test_mcp_oob_pending_has_no_address(tmp_path: Path) -> None:
    _, payload, blob = _mcp(tmp_path, None, {"YTMCP_APPROVAL__MODE": "oob"})
    assert payload["ok"] is False
    assert payload["error"]["code"] == "APPROVAL_PENDING"
    assert not ADDRESS.search(blob)
