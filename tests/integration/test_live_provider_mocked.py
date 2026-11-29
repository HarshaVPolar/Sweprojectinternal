"""Mocked integration tests for LiveYouTubeProvider and RecordingProvider."""

import json
import shutil
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from ytmcp.config import load_settings
from ytmcp.infra.oauth import READONLY, WRITE
from ytmcp.models import Video
from ytmcp.providers.api_provider import VIDEO_PARTS, ApiBackedProvider
from ytmcp.providers.base import YouTubeProvider
from ytmcp.providers.fixture import FixtureYouTubeProvider, fixture_key
from ytmcp.providers.live import LiveTransport, LiveYouTubeProvider
from ytmcp.providers.recording import RecordingProvider, RecordingTransport
from ytmcp.providers.transport import ApiHttpError, Params

pytestmark = pytest.mark.integration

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
    ("name", "op", "expected_requests"),
    [
        ("liked", lambda p: p.list_liked(), 2),
        ("liked10", lambda p: p.list_liked(10), 1),
        ("subs", lambda p: p.list_subscriptions(), 2),
        ("playlists", lambda p: p.list_playlists(), 1),
        ("items", lambda p: p.list_playlist_items("PLsynthetic01"), 1),
        ("items3", lambda p: p.list_playlist_items("PLsynthetic01", 3), 1),
        ("channel", lambda p: p.my_channel(), 1),
    ],
)
def test_contract_equal(
    client_tracker: list[httpx.Client],
    name: str,
    op: Callable[[Any], Any],
    expected_requests: int,
) -> None:
    req_log: list[httpx.Request] = []
    handler = serving_handler(req_log)
    live_p, _, _, _, _, _ = make_live(client_tracker, handler)
    fixture_p = FixtureYouTubeProvider(FIXTURES)

    live_res = op(live_p)
    fixture_res = op(fixture_p)

    assert live_res == fixture_res
    assert len(req_log) == expected_requests


@pytest.mark.parametrize(
    ("name", "op"),
    [
        ("liked", lambda p: p.list_liked()),
        ("subs", lambda p: p.list_subscriptions()),
        ("playlists", lambda p: p.list_playlists()),
        ("channel", lambda p: p.my_channel()),
    ],
)
def test_user_calls_use_oauth(
    client_tracker: list[httpx.Client],
    name: str,
    op: Callable[[Any], Any],
) -> None:
    req_log: list[httpx.Request] = []
    handler = serving_handler(req_log)
    live_p, _, _, _, creds, _ = make_live(client_tracker, handler)

    op(live_p)
    assert len(req_log) >= 1
    for req in req_log:
        assert req.headers.get("authorization") == f"Bearer {TOK}"
        parsed = parse_qs(req.url.query.decode("utf-8"))
        assert "key" not in parsed

    assert all(c == (READONLY,) for c in creds.calls)


def test_quota_recorded(client_tracker: list[httpx.Client]) -> None:
    req_log: list[httpx.Request] = []
    handler = serving_handler(req_log)
    live_p, _, records, _, _, _ = make_live(client_tracker, handler)

    records.clear()
    live_p.list_liked()
    assert records == [("videos_list", 1), ("videos_list", 1)]

    records.clear()
    live_p.list_playlists()
    assert records == [("playlists_list", 1)]

    records.clear()
    live_p.my_channel()
    assert records == [("channels_list", 1)]


def test_public_call_uses_key(client_tracker: list[httpx.Client]) -> None:
    captured: list[httpx.Request] = []

    def inline_handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(200, json={"items": []})

    live_p, _, _, _, creds, _ = make_live(client_tracker, inline_handler)
    res = live_p.get_videos(["vid00000001"])
    assert res == []

    assert len(captured) == 1
    req = captured[0]
    qs = parse_qs(req.url.query.decode("utf-8"))
    assert qs.get("key") == [KEY]
    assert "authorization" not in req.headers
    assert len(creds.calls) == 0


def test_writes(client_tracker: list[httpx.Client]) -> None:
    captured: list[httpx.Request] = []

    def inline_handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        if req.url.path == "/youtube/v3/playlists":
            return httpx.Response(200, json={"id": "PL1"})
        if req.url.path == "/youtube/v3/playlistItems":
            return httpx.Response(200, json={"id": "PLI1"})
        return httpx.Response(404, json={})

    live_p, _, records, _, creds, _ = make_live(client_tracker, inline_handler)

    pl_id = live_p.create_playlist("T", "D", "private")
    assert pl_id == "PL1"

    assert len(captured) == 1
    req1 = captured[0]
    assert req1.method == "POST"
    assert req1.url.path == "/youtube/v3/playlists"
    qs1 = parse_qs(req1.url.query.decode("utf-8"))
    assert qs1.get("part") == ["snippet,status"]
    assert "key" not in qs1
    assert req1.headers.get("authorization") == f"Bearer {TOK}"
    body1 = json.loads(req1.read())
    assert body1 == {
        "snippet": {"title": "T", "description": "D"},
        "status": {"privacyStatus": "private"},
    }
    assert creds.calls == [(WRITE,)]

    live_p.add_playlist_item("PL1", "vid00000001")

    assert len(captured) == 2
    req2 = captured[1]
    assert req2.method == "POST"
    assert req2.url.path == "/youtube/v3/playlistItems"
    qs2 = parse_qs(req2.url.query.decode("utf-8"))
    assert qs2.get("part") == ["snippet"]
    body2 = json.loads(req2.read())
    assert body2 == {
        "snippet": {
            "playlistId": "PL1",
            "resourceId": {"kind": "youtube#video", "videoId": "vid00000001"},
        }
    }
    assert creds.calls == [(WRITE,), (WRITE,)]

    assert records == [("playlists_insert", 50), ("playlist_items_insert", 50)]


def test_provider_type(client_tracker: list[httpx.Client]) -> None:
    live_p, _, _, _, _, _ = make_live(client_tracker, lambda r: httpx.Response(200, json={}))
    assert isinstance(live_p, YouTubeProvider)
    assert isinstance(live_p, ApiBackedProvider)


class FakeInnerTransport:
    """Simulated inner ApiTransport."""

    def __init__(
        self,
        handler: Callable[[str, Params], dict[str, Any]] | None = None,
    ) -> None:
        self.handler = handler
        self.calls: list[tuple[str, Params]] = []

    def call(self, method: str, params: Params) -> dict[str, Any]:
        self.calls.append((method, params))
        if self.handler is not None:
            return self.handler(method, params)
        return {"items": []}

    def post(
        self,
        method: str,
        params: Params,
        body: Any,
    ) -> dict[str, Any]:
        return {}


def test_recording_transport(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    inner = FakeInnerTransport(lambda m, p: {"result": "ok"})
    rec_transport = RecordingTransport(inner, raw_dir)

    # 1. Successful call
    params: dict[str, Any] = {"part": "snippet", "id": "test1"}
    res = rec_transport.call("videos_list", params)
    assert res == {"result": "ok"}

    expected_key = fixture_key("videos_list", params)
    rec_file = raw_dir / f"{expected_key}.json"
    assert rec_file.is_file()

    file_text = rec_file.read_text(encoding="utf-8")
    parsed_json = json.loads(file_text)
    assert parsed_json == {
        "method": "videos_list",
        "args": params,
        "response": {"result": "ok"},
    }
    assert "status" not in parsed_json

    expected_text = (
        json.dumps(
            {
                "method": "videos_list",
                "args": params,
                "response": {"result": "ok"},
            },
            sort_keys=True,
            indent=1,
            ensure_ascii=True,
        )
        + "\n"
    )
    assert file_text == expected_text

    # 2. ApiHttpError call
    def error_handler(m: str, p: Params) -> dict[str, Any]:
        raise ApiHttpError(403, {"error": "forbidden"})

    inner_err = FakeInnerTransport(error_handler)
    rec_transport_err = RecordingTransport(inner_err, raw_dir)
    err_params: dict[str, Any] = {"part": "snippet", "id": "err1"}
    with pytest.raises(ApiHttpError) as exc_info:
        rec_transport_err.call("videos_list", err_params)
    assert exc_info.value.status == 403

    err_key = fixture_key("videos_list", err_params)
    err_file = raw_dir / f"{err_key}.json"
    assert err_file.is_file()
    err_json = json.loads(err_file.read_text(encoding="utf-8"))
    assert err_json == {
        "method": "videos_list",
        "args": err_params,
        "status": 403,
        "response": {"error": "forbidden"},
    }

    # 3. Forbidden parameter cases
    forbidden_keys = ["key", "access_token", "refresh_token", "client_secret"]
    for f_key in forbidden_keys:
        inner_forbid = FakeInnerTransport()
        rec_transport_forbid = RecordingTransport(inner_forbid, raw_dir)
        with pytest.raises(ValueError):
            rec_transport_forbid.call("videos_list", {"part": "snippet", f_key: "secret"})
        assert len(inner_forbid.calls) == 0

    # 4. Post raises NotImplementedError
    with pytest.raises(NotImplementedError, match="Recording is read-only."):
        rec_transport.post("playlists_insert", {}, {})

    # 5. raw_dir created when missing
    nested_dir = tmp_path / "nested" / "dir"
    nested_rec = RecordingTransport(inner, nested_dir)
    nested_rec.call("channels_list", {"part": "id", "id": "UC1"})
    assert nested_dir.is_dir()

    # 6. Unrelated exceptions propagate without writing file
    def crash_handler(m: str, p: Params) -> dict[str, Any]:
        raise RuntimeError("database crashed")

    crash_inner = FakeInnerTransport(crash_handler)
    crash_rec = RecordingTransport(crash_inner, raw_dir)
    crash_params: dict[str, Any] = {"part": "id", "id": "crash"}
    with pytest.raises(RuntimeError, match="database crashed"):
        crash_rec.call("channels_list", crash_params)
    crash_key = fixture_key("channels_list", crash_params)
    assert not (raw_dir / f"{crash_key}.json").exists()


def test_record_and_replay(
    tmp_path: Path,
    make_video_item: Callable[..., dict[str, Any]],
) -> None:
    raw_dir = tmp_path / "recordings"

    def inner_handler(method: str, params: Params) -> dict[str, Any]:
        return {"items": [make_video_item("vid00000001")]}

    inner = FakeInnerTransport(inner_handler)
    provider = RecordingProvider(inner, raw_dir)

    videos = provider.get_videos(["vid00000001"])
    assert isinstance(videos, list)
    assert len(videos) == 1
    assert isinstance(videos[0], Video)
    assert videos[0].id == "vid00000001"

    key = fixture_key("videos_list", {"part": VIDEO_PARTS, "id": "vid00000001"})
    rec_file = raw_dir / f"{key}.json"
    assert rec_file.is_file()

    # Copy recording into a new directory and replay via FixtureYouTubeProvider
    replay_dir = tmp_path / "replay"
    replay_dir.mkdir()
    shutil.copy(rec_file, replay_dir / f"{key}.json")

    replayed_provider = FixtureYouTubeProvider(replay_dir)
    replayed_videos = replayed_provider.get_videos(["vid00000001"])
    assert replayed_videos == videos


def test_from_settings_builds_a_working_transport() -> None:
    captured: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(200, json={"items": []})

    records: list[tuple[str, int]] = []
    transport = LiveTransport.from_settings(
        load_settings(env={}),
        api_key=KEY,
        quota_recorder=lambda m, u: records.append((m, u)),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert LiveYouTubeProvider(transport).get_videos(["vid00000001"]) == []
    assert parse_qs(captured[0].url.query.decode("utf-8")).get("key") == [KEY]
    assert records == [("videos_list", 1)]
