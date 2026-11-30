"""Regression: the live provider must use the OAuth manager for user-scoped calls.

Before the fix, build_runtime gave the live provider only YT_API_KEY, so every call that reads
the user's account (likes, subscriptions, playlists, mine=true) or writes a playlist answered
AUTH_REQUIRED even when the user had authorised the app. See HANDOFF.md section 10, gap 1.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ytmcp.config import load_settings
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.oauth import READONLY, WRITE, AuthStatus, Credentials
from ytmcp.server import build_runtime, build_server

pytestmark = pytest.mark.negative

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
TOKEN = "ya29.REGRESSIONaccessTOKENvalue0123456789"
API_KEY = "AIza" + "DUMMYKEYfortestsonly" + "0" * 15
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "youtube"
MY_CHANNEL = json.loads((FIXTURES / "channels_list__4041f20324104019.json").read_text())["response"]


class FakeOAuth:
    """An authorised user: hands out TOKEN and remembers which scopes were asked for."""

    def __init__(self) -> None:
        self.requested: list[tuple[str, ...]] = []

    def credentials(self, scopes: Any, *, interactive: bool = True) -> Credentials:
        self.requested.append(tuple(scopes))
        return Credentials(
            access_token=TOKEN, expires_at=NOW + timedelta(hours=1), scopes=(READONLY, WRITE)
        )

    def auth_status(self) -> AuthStatus:
        return AuthStatus(
            has_token=True, scopes=(READONLY, WRITE), expires_at=NOW + timedelta(hours=1)
        )


class Recorder:
    """A mocked YouTube API that records each request's path, auth header and key."""

    def __init__(self) -> None:
        self.seen: list[dict[str, Any]] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append(
            {
                "method": req.method,
                "path": req.url.path,
                "auth": req.headers.get("Authorization"),
                "key": req.url.params.get("key"),
            }
        )
        if req.url.path.endswith("/channels"):
            return httpx.Response(200, json=MY_CHANNEL)
        if req.method == "POST" and req.url.path.endswith("/playlists"):
            return httpx.Response(200, json={"id": "PLregression0001"})
        return httpx.Response(200, json={"items": []})


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    recorder = Recorder()
    real_client = httpx.Client
    monkeypatch.setattr(
        "ytmcp.providers.live.httpx.Client",
        lambda *a, **k: real_client(transport=httpx.MockTransport(recorder)),
    )
    for var in ("YT_API_KEY", "YT_CLIENT_ID", "YT_CLIENT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    return recorder


def _runtime(tmp_path: Path, oauth: Any) -> Any:
    settings = load_settings(env={"YTMCP_DATA_DIR": str(tmp_path), "YTMCP_PROVIDER": "live"})
    return build_runtime(settings, FakeClock(NOW), oauth=oauth)


def test_user_reads_use_the_oauth_token(tmp_path: Path, api: Recorder) -> None:
    oauth = FakeOAuth()
    rt = _runtime(tmp_path, oauth)

    rt.provider.list_liked(50)
    rt.provider.list_subscriptions(50)
    assert rt.provider.my_channel() is not None

    assert len(api.seen) == 3
    assert all(r["auth"] == f"Bearer {TOKEN}" for r in api.seen)
    assert all(r["key"] is None for r in api.seen)
    assert oauth.requested and all(s == (READONLY,) for s in oauth.requested)


def test_writes_ask_for_the_write_scope(tmp_path: Path, api: Recorder) -> None:
    oauth = FakeOAuth()
    rt = _runtime(tmp_path, oauth)

    assert rt.provider.create_playlist("Regression", "", "private") == "PLregression0001"
    assert api.seen[-1]["method"] == "POST"
    assert api.seen[-1]["auth"] == f"Bearer {TOKEN}"
    assert oauth.requested[-1] == (WRITE,)


def test_public_reads_still_prefer_the_api_key(
    tmp_path: Path, api: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("YT_API_KEY", API_KEY)
    oauth = FakeOAuth()
    rt = _runtime(tmp_path, oauth)

    rt.provider.get_videos(["abcdefghijk"])
    rt.provider.list_liked(50)

    public, user = api.seen
    assert public["key"] == API_KEY and public["auth"] is None
    assert user["auth"] == f"Bearer {TOKEN}" and user["key"] is None


def test_tool_reaches_the_user_account_and_never_shows_the_token(
    tmp_path: Path, api: Recorder
) -> None:
    settings = load_settings(env={"YTMCP_DATA_DIR": str(tmp_path), "YTMCP_PROVIDER": "live"})
    server = build_server(settings, FakeClock(NOW), oauth=FakeOAuth())

    res = asyncio.run(server.call_tool("analyse_engagement", {"period": "all"}))
    content = res.content if hasattr(res, "content") else res
    payload = json.loads(content[1].text)
    assert payload["ok"] is True, payload
    assert any(r["auth"] == f"Bearer {TOKEN}" for r in api.seen)
    assert TOKEN not in "".join(c.text for c in content)


def test_without_authorisation_user_reads_stay_auth_required(tmp_path: Path, api: Recorder) -> None:
    """The real OAuth manager with no stored token and no client ID refuses without any request."""
    settings = load_settings(env={"YTMCP_DATA_DIR": str(tmp_path), "YTMCP_PROVIDER": "live"})
    server = build_server(settings, FakeClock(NOW))

    res = asyncio.run(server.call_tool("analyse_engagement", {"period": "all"}))
    content = res.content if hasattr(res, "content") else res
    payload = json.loads(content[1].text)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "AUTH_REQUIRED"
    assert api.seen == []
