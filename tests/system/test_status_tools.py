"""Status tools, resources and quota reporting (B30, QTA-6, UI-5, SEC-11)."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from similar_helpers import FIXTURES
from ytmcp.config import load_settings
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect
from ytmcp.infra.oauth import AuthStatus, Credentials
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.server import build_server

pytestmark = pytest.mark.system

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
PLANTED = "ya29.PLANTEDtokenVALUEnevershow0123456789"
SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
OPEN = "[[UNTRUSTED_YOUTUBE_TEXT]]"
URIS = {"youtube://quota/status", "youtube://auth/status"}
TEMPLATES = {"youtube://video/{id}", "youtube://playlist/proposal/{id}"}
PROPOSE = {
    "topic": "linear algebra",
    "total_duration": 7200,
    "max_video_duration": 1200,
    "language": "en",
}
VIDEO = "-7etvZSBxlk"


class FakeOAuth:
    """Has a token; every secret-bearing attribute holds the planted value."""

    access_token = PLANTED
    refresh_token = PLANTED

    def auth_status(self) -> AuthStatus:
        return AuthStatus(has_token=True, scopes=(SCOPE,), expires_at=NOW + timedelta(hours=1))

    def credentials(self, *args: Any, **kwargs: Any) -> Credentials:
        return Credentials(
            access_token=PLANTED, expires_at=NOW + timedelta(hours=1), scopes=(SCOPE,)
        )

    def __str__(self) -> str:
        return PLANTED


def _settings(tmp_path: Path, **env: str) -> Any:
    return load_settings(env={"YTMCP_DATA_DIR": str(tmp_path), **env})


def _fixture_server(tmp_path: Path, oauth: Any = None) -> Any:
    settings = _settings(tmp_path)
    return build_server(
        settings, FakeClock(NOW), provider=FixtureYouTubeProvider(FIXTURES), oauth=oauth
    )


def call(server: Any, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    res = asyncio.run(server.call_tool(name, args or {}))
    content = res.content if hasattr(res, "content") else res
    return json.loads(content[1].text)  # type: ignore[no-any-return]


def read(server: Any, uri: str) -> str:
    contents = asyncio.run(server.read_resource(uri))
    return "".join(getattr(c, "content", None) or getattr(c, "text", "") for c in contents)


def test_four_resources_are_registered(tmp_path: Path) -> None:
    server = _fixture_server(tmp_path)
    listed = {str(r.uri) for r in asyncio.run(server.list_resources())}
    templates = {t.uri_template for t in asyncio.run(server.list_resource_templates())}
    assert URIS <= listed
    assert TEMPLATES <= templates


def test_quota_status_tool_and_resource_use_the_real_ledger(tmp_path: Path) -> None:
    server = _fixture_server(tmp_path)
    conn = connect(tmp_path / "ytmcp.db")
    QuotaLedger(conn, FakeClock(NOW)).record("earlier", "search_list", 100)
    conn.close()

    payload = call(server, "get_quota_status")
    assert payload["ok"] is True
    data = payload["data"]
    assert data["used_today"] == 100
    assert set(data) == {
        "used_today",
        "remaining",
        "reserve",
        "machine_remaining",
        "reset_at",
        "exhausted",
    }
    assert not any("Stub" in n for n in payload["notices"])
    assert json.loads(read(server, "youtube://quota/status"))["used_today"] == 100


def test_spending_result_reports_units_spent_and_remaining(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = next(
        item
        for path in sorted(FIXTURES.glob("videos_list__*.json"))
        for item in json.loads(path.read_text(encoding="utf-8"))["response"].get("items", [])
        if item["id"] == VIDEO
    )
    requests: list[str] = []

    def answer(req: httpx.Request) -> httpx.Response:
        requests.append(str(req.url))
        return httpx.Response(200, json={"items": [raw]})

    real_client = httpx.Client
    monkeypatch.setattr(
        "ytmcp.providers.live.httpx.Client",
        lambda *a, **k: real_client(transport=httpx.MockTransport(answer)),
    )
    monkeypatch.setenv("YT_API_KEY", "AIza" + "DUMMYKEYfortestsonly" + "0" * 15)
    server = build_server(_settings(tmp_path, YTMCP_PROVIDER="live"), FakeClock(NOW))

    before = call(server, "get_quota_status")["data"]["remaining"]
    payload = call(server, "summarise_video", {"video": VIDEO})
    assert payload["ok"] is True, payload
    assert len(requests) == 1
    assert payload["quota"]["spent"] == 1
    assert payload["quota"]["remaining"] == before - 1
    assert call(server, "get_quota_status")["data"]["used_today"] == 1

    # The video is now cached: the resource reads it without any API call.
    text = read(server, f"youtube://video/{VIDEO}")
    assert json.loads(text)["id"] == VIDEO
    assert OPEN in text
    assert len(requests) == 1


def test_uncached_video_resource_makes_no_call(tmp_path: Path) -> None:
    class Refuse(FixtureYouTubeProvider):
        def get_videos(self, ids: Any) -> Any:
            raise AssertionError("the video resource must not call the API")

    server = build_server(_settings(tmp_path), FakeClock(NOW), provider=Refuse(FIXTURES))
    text = read(server, "youtube://video/abcdefghijk")
    assert "not cached" in text.lower()


def test_auth_status_reports_scopes_and_never_a_token(tmp_path: Path) -> None:
    server = _fixture_server(tmp_path, oauth=FakeOAuth())
    payload = call(server, "get_auth_status")
    assert payload["ok"] is True
    data = payload["data"]
    assert data["has_token"] is True
    assert data["scopes"] == [SCOPE]
    assert data["expires_at"] is not None
    assert data["channel_present"] is True
    assert json.loads(read(server, "youtube://auth/status"))["has_token"] is True

    # Plant the token and look for it in every tool and resource output.
    outputs = [json.dumps(payload), read(server, "youtube://auth/status")]
    outputs.append(json.dumps(call(server, "get_quota_status")))
    outputs.append(read(server, "youtube://quota/status"))
    proposal = call(server, "propose_playlist", PROPOSE)
    outputs.append(json.dumps(proposal))
    outputs.append(read(server, f"youtube://playlist/proposal/{proposal['data']['proposal_id']}"))
    assert all(PLANTED not in out for out in outputs)


def test_no_token_is_reported_not_an_error(tmp_path: Path) -> None:
    class NoToken(FakeOAuth):
        def auth_status(self) -> AuthStatus:
            return AuthStatus(has_token=False, scopes=(), expires_at=None)

    payload = call(_fixture_server(tmp_path, oauth=NoToken()), "get_auth_status")
    assert payload["ok"] is True
    assert payload["data"] == {
        "has_token": False,
        "scopes": [],
        "expires_at": None,
        "channel_present": None,
    }


def test_proposal_resource_has_no_approval_data(tmp_path: Path) -> None:
    server = _fixture_server(tmp_path)
    proposal = call(server, "propose_playlist", PROPOSE)
    pid = proposal["data"]["proposal_id"]
    text = read(server, f"youtube://playlist/proposal/{pid}")
    data = json.loads(text)
    assert data["proposal_id"] == pid
    assert data["state"] == "PROPOSED"
    assert data["expires_at"]
    assert data["items"] and all(i["title"].startswith(OPEN) for i in data["items"])
    assert "approval" not in text.lower()
    assert "items_hash" not in data
    assert (
        "unknown"
        in read(server, "youtube://playlist/proposal/00000000-0000-4000-8000-000000000000").lower()
    )
