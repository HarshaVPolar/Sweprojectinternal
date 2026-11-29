"""Negative tests for API error translation and handling."""

import json
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from ytmcp.config import load_settings
from ytmcp.errors import (
    ChannelRequired,
    NotFoundOrPrivate,
    QuotaExhausted,
    RateLimited,
    ReauthRequired,
    UpstreamError,
    YtmcpError,
)
from ytmcp.providers.fixture import FixtureYouTubeProvider, fixture_key
from ytmcp.providers.live import LiveYouTubeProvider

pytestmark = pytest.mark.negative

KEY: str = "AI" + "za" + "k" * 35
TOK: str = "ya" + "29." + "tok"

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
FIXTURES: Path = REPO_ROOT / "tests" / "fixtures" / "youtube"

PATH_TO_METHOD: dict[str, str] = {
    "/youtube/v3/videos": "videos_list",
    "/youtube/v3/search": "search_list",
    "/youtube/v3/channels": "channels_list",
    "/youtube/v3/subscriptions": "subscriptions_list",
    "/youtube/v3/playlists": "playlists_list",
    "/youtube/v3/playlistItems": "playlist_items_list",
    "/youtube/v3/videoCategories": "video_categories_list",
}


class FakeToken:
    """Mock token holder."""

    def __init__(self, token: str) -> None:
        self.access_token = token


class CredentialsStub:
    """Mock credentials callable recording requested scopes."""

    def __init__(self, token: str = TOK) -> None:
        self.token = token
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, scopes: tuple[str, ...]) -> FakeToken:
        self.calls.append(tuple(scopes))
        return FakeToken(self.token)


class FixedRng:
    """Deterministic RNG returning 0.1 jitter."""

    def uniform(self, a: float, b: float) -> float:
        return 0.1


def serving_handler(
    log: list[httpx.Request],
) -> Callable[[httpx.Request], httpx.Response]:
    """Serve recorded synthetic fixtures mapped from request path and query."""

    def handler(request: httpx.Request) -> httpx.Response:
        log.append(request)
        method = PATH_TO_METHOD[request.url.path]
        parsed_qs = parse_qs(request.url.query.decode("utf-8"), keep_blank_values=True)
        params: dict[str, Any] = {}
        for k, v in parsed_qs.items():
            if k == "key":
                continue
            val: Any = v[0]
            if k == "maxResults":
                val = int(val)
            params[k] = val

        key = fixture_key(method, params)
        file_path = FIXTURES / f"{key}.json"
        if not file_path.is_file():
            raise AssertionError(f"Expected fixture file {file_path.name} not found")

        with open(file_path, encoding="utf-8") as f:
            data = json.load(f)

        status = data.get("status", 200)
        return httpx.Response(status, json=data["response"])

    return handler


@pytest.fixture
def client_tracker() -> Generator[list[httpx.Client], None, None]:
    """Track and close every httpx.Client created during tests."""
    clients: list[httpx.Client] = []
    try:
        yield clients
    finally:
        for c in clients:
            c.close()


def make_live(
    client_tracker: list[httpx.Client],
    handler: Callable[[httpx.Request], httpx.Response],
    **kw: Any,
) -> tuple[
    LiveYouTubeProvider,
    list[httpx.Request],
    list[tuple[str, int]],
    list[float],
    CredentialsStub,
    httpx.Client,
]:
    """Factory creating LiveYouTubeProvider with tracked dependencies."""
    requests: list[httpx.Request] = []

    def wrapped_handler(req: httpx.Request) -> httpx.Response:
        return handler(req)

    client = httpx.Client(transport=httpx.MockTransport(wrapped_handler))
    client_tracker.append(client)

    quota_records: list[tuple[str, int]] = []

    def record_quota(method: str, units: int) -> None:
        quota_records.append((method, units))

    sleeps: list[float] = []
    creds = CredentialsStub()
    rng = FixedRng()

    settings = kw.pop("settings", load_settings(env={}))
    credentials = kw.pop("credentials", creds)
    api_key = kw.pop("api_key", KEY)
    quota_recorder = kw.pop("quota_recorder", record_quota)
    sleep = kw.pop("sleep", sleeps.append)
    rng_val = kw.pop("rng", rng)

    provider = LiveYouTubeProvider.create(
        http_client=client,
        settings=settings,
        credentials=credentials,
        api_key=api_key,
        quota_recorder=quota_recorder,
        sleep=sleep,
        rng=rng_val,
        **kw,
    )
    return provider, requests, quota_records, sleeps, creds, client


@pytest.mark.parametrize(
    ("err_id", "expected_exc", "expected_requests", "expected_sleeps"),
    [
        ("errquota001", QuotaExhausted, 1, 0),
        ("errsignup01", ChannelRequired, 1, 0),
        ("errreauth01", ReauthRequired, 1, 0),
        ("errrate0001", RateLimited, 4, 3),
        ("errserver01", UpstreamError, 4, 3),
    ],
)
def test_synthetic_error_fixtures(
    client_tracker: list[httpx.Client],
    err_id: str,
    expected_exc: type[YtmcpError],
    expected_requests: int,
    expected_sleeps: int,
) -> None:
    req_log: list[httpx.Request] = []
    handler = serving_handler(req_log)
    live_p, _, _, sleeps, _, _ = make_live(client_tracker, handler)

    with pytest.raises(expected_exc) as exc_info:
        live_p.get_videos([err_id])

    err = exc_info.value
    assert err.code == expected_exc.code
    assert err.retryable == expected_exc.retryable
    assert KEY not in str(err) and KEY not in repr(err)
    assert TOK not in str(err) and TOK not in repr(err)
    assert len(req_log) == expected_requests
    assert len(sleeps) == expected_sleeps


def test_write_errors(client_tracker: list[httpx.Client]) -> None:
    captured: list[httpx.Request] = []

    def inline_handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(
            403,
            json={"error": {"errors": [{"reason": "youtubeSignupRequired"}]}},
        )

    live_p, _, _, _, _, _ = make_live(client_tracker, inline_handler)

    with pytest.raises(ChannelRequired):
        live_p.create_playlist("T", "D", "private")

    assert len(captured) == 1


def test_auth_error_on_write(client_tracker: list[httpx.Client]) -> None:
    captured: list[httpx.Request] = []

    def inline_handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(401, json={"error": {"message": "unauthorized"}})

    live_p, _, _, _, _, _ = make_live(client_tracker, inline_handler)

    with pytest.raises(ReauthRequired):
        live_p.create_playlist("T", "D", "private")

    assert len(captured) == 1


def test_not_found_on_get(client_tracker: list[httpx.Client]) -> None:
    captured: list[httpx.Request] = []

    def inline_handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(404, json={"error": {"message": "channel not found"}})

    live_p, _, _, _, _, _ = make_live(client_tracker, inline_handler)

    with pytest.raises(NotFoundOrPrivate):
        live_p.get_channels(["UCnonexistent0000000000"])

    assert len(captured) == 1


@pytest.mark.parametrize(
    ("err_id", "expected_exc"),
    [
        ("errquota001", QuotaExhausted),
        ("errsignup01", ChannelRequired),
        ("errreauth01", ReauthRequired),
        ("errrate0001", RateLimited),
        ("errserver01", UpstreamError),
    ],
)
def test_fixture_provider_error_parity(
    err_id: str,
    expected_exc: type[YtmcpError],
) -> None:
    fixture_p = FixtureYouTubeProvider(FIXTURES)
    with pytest.raises(expected_exc):
        fixture_p.get_videos([err_id])
