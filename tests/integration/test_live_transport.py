"""Integration tests for LiveTransport HTTP client."""

from collections.abc import Callable, Generator
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from ytmcp.config import load_settings
from ytmcp.errors import (
    AuthRequired,
    ErrorCode,
    ReauthRequired,
    UpstreamError,
)
from ytmcp.infra.oauth import READONLY, WRITE
from ytmcp.providers.live import LiveTransport
from ytmcp.providers.transport import (
    ApiHttpError,
    ApiTransport,
    translate_api_error,
)

pytestmark = pytest.mark.integration

KEY: str = "AI" + "za" + "k" * 35
TOK: str = "ya" + "29." + "tok"


class FakeToken:
    """Mock token holder with access_token attribute."""

    def __init__(self, token: str) -> None:
        self.access_token = token


class FakeCredentials:
    """Mock credentials callable recording requested scopes."""

    def __init__(
        self,
        token: str = TOK,
        exc: Exception | None = None,
    ) -> None:
        self.token = token
        self.exc = exc
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, scopes: tuple[str, ...]) -> FakeToken:
        self.calls.append(tuple(scopes))
        if self.exc is not None:
            raise self.exc
        return FakeToken(self.token)


def err(*reasons: str) -> dict[str, Any]:
    """Helper returning standard YouTube API error payload."""
    return {"error": {"errors": [{"reason": reason} for reason in reasons]}}


class FixedRng:
    """Deterministic RNG returning fixed jitter for tests."""

    def uniform(self, a: float, b: float) -> float:
        return 0.1


@pytest.fixture
def client_factory() -> Generator[
    Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
    None,
    None,
]:
    """Track and close every httpx.Client created during tests."""
    clients: list[httpx.Client] = []

    def _create(
        handler: Callable[[httpx.Request], httpx.Response],
    ) -> httpx.Client:
        client = httpx.Client(transport=httpx.MockTransport(handler))
        clients.append(client)
        return client

    try:
        yield _create
    finally:
        for c in clients:
            c.close()


def make_transport(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
    handler: Callable[[httpx.Request], httpx.Response],
    **kwargs: Any,
) -> tuple[LiveTransport, list[httpx.Request], list[float]]:
    """Helper to instantiate LiveTransport with injected test doubles."""
    requests: list[httpx.Request] = []

    def wrapped_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = client_factory(wrapped_handler)
    env = kwargs.pop("env", {})
    settings = load_settings(env=env)
    sleeps: list[float] = []

    def record_sleep(d: float) -> None:
        sleeps.append(d)

    rng = kwargs.pop("rng", FixedRng())
    sleep = kwargs.pop("sleep", record_sleep)
    transport = LiveTransport(
        http_client=client,
        settings=settings,
        sleep=sleep,
        rng=rng,
        **kwargs,
    )
    return transport, requests, sleeps


def parse_query_params(request: httpx.Request) -> dict[str, str]:
    """Extract query parameters as flat dictionary of strings."""
    parsed = urlparse(str(request.url))
    qs = parse_qs(parsed.query, keep_blank_values=True)
    return {k: v[0] for k, v in qs.items()}


def test_read_paths_and_key(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    cases = [
        ("videos_list", {"part": "snippet", "id": "a"}, "/videos"),
        (
            "search_list",
            {"part": "snippet", "q": "x", "type": "video", "maxResults": 5},
            "/search",
        ),
        ("channels_list", {"part": "id", "id": "UC1"}, "/channels"),
        (
            "video_categories_list",
            {"part": "snippet", "regionCode": "US"},
            "/videoCategories",
        ),
        ("playlists_list", {"part": "snippet", "channelId": "UC1"}, "/playlists"),
    ]

    for method, params, path in cases:
        captured: list[httpx.Request] = []

        def handler(req: httpx.Request, target: list[httpx.Request] = captured) -> httpx.Response:
            target.append(req)
            return httpx.Response(200, json={"items": []})

        creds = FakeCredentials()
        params_copy = dict(params)
        transport, _, _ = make_transport(
            client_factory,
            handler,
            api_key=KEY,
            credentials=creds,
        )

        res = transport.call(method, params_copy)
        assert res == {"items": []}
        assert params_copy == params

        assert len(captured) == 1
        req = captured[0]
        assert req.method == "GET"
        assert req.url.path == f"/youtube/v3{path}"
        query = parse_query_params(req)
        for k, v in params.items():
            assert query[k] == str(v)
        assert query["key"] == KEY
        assert "authorization" not in req.headers
        assert len(creds.calls) == 0


def test_oauth_required(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    oauth_cases = [
        ("subscriptions_list", {"part": "snippet", "mine": "true"}),
        ("videos_list", {"part": "snippet", "myRating": "like"}),
        ("channels_list", {"part": "id", "mine": "true"}),
        ("playlists_list", {"part": "snippet", "mine": "true"}),
    ]

    for method, params in oauth_cases:
        captured: list[httpx.Request] = []

        def handler(req: httpx.Request, target: list[httpx.Request] = captured) -> httpx.Response:
            target.append(req)
            return httpx.Response(200, json={"items": []})

        creds = FakeCredentials()
        transport, _, _ = make_transport(
            client_factory,
            handler,
            api_key=KEY,
            credentials=creds,
        )

        res = transport.call(method, params)
        assert res == {"items": []}
        assert len(captured) == 1
        req = captured[0]
        assert req.headers["authorization"] == f"Bearer {TOK}"
        query = parse_query_params(req)
        assert "key" not in query
        assert creds.calls == [(READONLY,)]

        # With credentials=None and api_key=KEY: each raises AuthRequired
        transport_no_oauth, _, _ = make_transport(
            client_factory,
            handler,
            api_key=KEY,
            credentials=None,
        )
        with pytest.raises(AuthRequired):
            transport_no_oauth.call(method, params)

    # Verify presence of mine or myRating triggers OAuth even when value is "false"
    captured_false: list[httpx.Request] = []

    def handler_false(req: httpx.Request) -> httpx.Response:
        captured_false.append(req)
        return httpx.Response(200, json={"items": []})

    creds_false = FakeCredentials()
    transport_false, _, _ = make_transport(
        client_factory,
        handler_false,
        api_key=KEY,
        credentials=creds_false,
    )
    transport_false.call("channels_list", {"part": "id", "mine": "false"})
    assert len(captured_false) == 1
    assert captured_false[0].headers["authorization"] == f"Bearer {TOK}"
    assert "key" not in parse_query_params(captured_false[0])


def test_playlist_items_preference(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    params = {"part": "snippet", "playlistId": "PL1"}

    # 1. With credentials and api_key: use Bearer and no key
    t1, reqs1, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=KEY,
        credentials=FakeCredentials(),
    )
    t1.call("playlist_items_list", params)
    assert reqs1[0].headers["authorization"] == f"Bearer {TOK}"
    assert "key" not in parse_query_params(reqs1[0])

    # 2. With only api_key: use API key and no Authorization
    t2, reqs2, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=KEY,
        credentials=None,
    )
    t2.call("playlist_items_list", params)
    assert "authorization" not in reqs2[0].headers
    assert parse_query_params(reqs2[0])["key"] == KEY

    # 3. With only credentials: use Bearer
    t3, reqs3, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=None,
        credentials=FakeCredentials(),
    )
    t3.call("playlist_items_list", params)
    assert reqs3[0].headers["authorization"] == f"Bearer {TOK}"
    assert "key" not in parse_query_params(reqs3[0])

    # 4. With neither: AuthRequired mentioning YT_API_KEY and no request
    t4, reqs4, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=None,
        credentials=None,
    )
    with pytest.raises(AuthRequired) as exc4:
        t4.call("playlist_items_list", params)
    assert "YT_API_KEY" in str(exc4.value)
    assert len(reqs4) == 0

    # Fallback cases:
    # A. With credentials and api_key, if credentials raises AuthRequired, use API key
    creds_auth_err = FakeCredentials(exc=AuthRequired("User not signed in"))
    t5, reqs5, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=KEY,
        credentials=creds_auth_err,
    )
    t5.call("playlist_items_list", params)
    assert len(reqs5) == 1
    assert "authorization" not in reqs5[0].headers
    assert parse_query_params(reqs5[0])["key"] == KEY

    # B. If credentials raises ReauthRequired, propagate it; do not fall back
    t6, reqs6, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=KEY,
        credentials=FakeCredentials(exc=ReauthRequired("Token revoked")),
    )
    with pytest.raises(ReauthRequired):
        t6.call("playlist_items_list", params)
    assert len(reqs6) == 0

    # C. If credentials raises UpstreamError, propagate it; do not fall back
    t7, reqs7, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=KEY,
        credentials=FakeCredentials(exc=UpstreamError("Token refresh network err")),
    )
    with pytest.raises(UpstreamError):
        t7.call("playlist_items_list", params)
    assert len(reqs7) == 0

    # D. If credentials raises unrelated exception, propagate it; do not fall back
    t8, reqs8, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=KEY,
        credentials=FakeCredentials(exc=RuntimeError("unexpected crash")),
    )
    with pytest.raises(RuntimeError, match="unexpected crash"):
        t8.call("playlist_items_list", params)
    assert len(reqs8) == 0

    # E. If credentials raises AuthRequired and no API key exists, propagate AuthRequired
    t9, reqs9, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=None,
        credentials=FakeCredentials(exc=AuthRequired("No token")),
    )
    with pytest.raises(AuthRequired):
        t9.call("playlist_items_list", params)
    assert len(reqs9) == 0


def test_read_without_key_uses_oauth(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    params = {"part": "snippet", "id": "vid123"}
    # With credentials only, use Bearer header
    t1, reqs1, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=None,
        credentials=FakeCredentials(),
    )
    t1.call("videos_list", params)
    assert reqs1[0].headers["authorization"] == f"Bearer {TOK}"
    assert "key" not in parse_query_params(reqs1[0])

    # With neither credentials nor API key, raise AuthRequired mentioning YT_API_KEY
    t2, reqs2, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=None,
        credentials=None,
    )
    with pytest.raises(AuthRequired) as exc_info:
        t2.call("videos_list", params)
    assert "YT_API_KEY" in str(exc_info.value)
    assert len(reqs2) == 0


def test_writes(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    creds = FakeCredentials()
    transport, reqs, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"id": "pl123"}),
        api_key=KEY,
        credentials=creds,
    )

    body = {"snippet": {"title": "T"}}
    res = transport.post("playlists_insert", {"part": "snippet,status"}, body)
    assert res == {"id": "pl123"}

    assert len(reqs) == 1
    req = reqs[0]
    assert req.method == "POST"
    assert req.url.path == "/youtube/v3/playlists"
    query = parse_query_params(req)
    assert query["part"] == "snippet,status"
    assert "key" not in query
    assert req.headers["authorization"] == f"Bearer {TOK}"
    import json

    assert json.loads(req.read()) == body
    assert creds.calls == [(WRITE,)]

    # playlist_items_insert posts to /playlistItems
    transport.post("playlist_items_insert", {"part": "snippet"}, {"snippet": {}})
    assert len(reqs) == 2
    assert reqs[1].url.path == "/youtube/v3/playlistItems"
    assert creds.calls == [(WRITE,), (WRITE,)]

    # Without credentials, raise AuthRequired and make no request
    transport_no_creds, reqs_no_creds, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={}),
        api_key=KEY,
        credentials=None,
    )
    with pytest.raises(AuthRequired):
        transport_no_creds.post("playlists_insert", {"part": "snippet"}, {"snippet": {}})
    assert len(reqs_no_creds) == 0


def test_wrong_kind(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    creds = FakeCredentials()
    transport, reqs, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={}),
        api_key=KEY,
        credentials=creds,
    )

    with pytest.raises(ValueError):
        transport.call("playlists_insert", {})

    with pytest.raises(ValueError):
        transport.post("videos_list", {}, {})

    with pytest.raises(ValueError):
        transport.call("nope", {})

    with pytest.raises(ValueError):
        transport.post("nope", {}, {})

    assert len(reqs) == 0
    assert len(creds.calls) == 0


def test_success_and_quota(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    quota_calls: list[tuple[str, int]] = []

    def record_quota(method: str, units: int) -> None:
        quota_calls.append((method, units))

    transport, _, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"kind": "youtube#videoListResponse"}),
        api_key=KEY,
        quota_recorder=record_quota,
        credentials=FakeCredentials(),
    )

    r1 = transport.call("videos_list", {"part": "id"})
    assert r1 == {"kind": "youtube#videoListResponse"}
    assert quota_calls == [("videos_list", 1)]

    transport.call("search_list", {"part": "snippet", "q": "test"})
    assert quota_calls[-1] == ("search_list", 100)

    transport.post("playlists_insert", {"part": "snippet"}, {"snippet": {}})
    assert quota_calls[-1] == ("playlists_insert", 50)

    # Overridden cost via environment
    quota_env_calls: list[tuple[str, int]] = []
    transport_env, _, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"items": []}),
        api_key=KEY,
        quota_recorder=lambda m, u: quota_env_calls.append((m, u)),
        env={"YTMCP_QUOTA__COSTS__VIDEOS_LIST": "7"},
    )
    transport_env.call("videos_list", {"part": "id"})
    assert quota_env_calls == [("videos_list", 7)]

    # With quota_recorder=None, successful calls work normally
    transport_none, _, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(200, json={"ok": True}),
        api_key=KEY,
        quota_recorder=None,
    )
    assert transport_none.call("videos_list", {"part": "id"}) == {"ok": True}

    # A failed call (404) records nothing
    quota_fail_calls: list[tuple[str, int]] = []
    transport_fail, _, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(404, json={}),
        api_key=KEY,
        quota_recorder=lambda m, u: quota_fail_calls.append((m, u)),
    )
    with pytest.raises(ApiHttpError):
        transport_fail.call("videos_list", {"part": "id"})
    assert len(quota_fail_calls) == 0

    # Retried successful call records quota exactly once
    retried_calls: list[tuple[str, int]] = []
    attempts = 0

    def retry_handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "service unavailable"})
        return httpx.Response(200, json={"items": []})

    transport_retry, _, _ = make_transport(
        client_factory,
        retry_handler,
        api_key=KEY,
        quota_recorder=lambda m, u: retried_calls.append((m, u)),
    )
    transport_retry.call("videos_list", {"part": "id"})
    assert retried_calls == [("videos_list", 1)]


def test_bad_success_body(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    bad_responses = [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["a", "b"]),
        httpx.Response(200, text=""),
        httpx.Response(200, json=123),
    ]

    for resp in bad_responses:
        quota_called = False

        def record_quota(m: str, u: int) -> None:
            nonlocal quota_called
            quota_called = True

        transport, _, _ = make_transport(
            client_factory,
            lambda r, response=resp: response,
            api_key=KEY,
            quota_recorder=record_quota,
        )
        with pytest.raises(UpstreamError) as exc:
            transport.call("videos_list", {"part": "snippet"})
        assert str(exc.value) == "YouTube returned an unexpected response."
        assert not quota_called


def test_retry_5xx(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    attempts = 0
    quota_calls: list[tuple[str, int]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            return httpx.Response(503, json={"error": "temp error"})
        return httpx.Response(200, json={"items": []})

    transport, reqs, sleeps = make_transport(
        client_factory,
        handler,
        api_key=KEY,
        quota_recorder=lambda m, u: quota_calls.append((m, u)),
    )

    res = transport.call("videos_list", {"part": "id"})
    assert res == {"items": []}
    assert len(reqs) == 3
    assert sleeps == [0.6, 1.1]
    assert quota_calls == [("videos_list", 1)]


def test_retry_exhausted_5xx(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    transport, reqs, sleeps = make_transport(
        client_factory,
        lambda r: httpx.Response(500, json={"error": {"message": "fatal"}}),
        api_key=KEY,
    )

    with pytest.raises(ApiHttpError) as exc:
        transport.call("videos_list", {"part": "id"})
    assert exc.value.status == 500
    assert exc.value.body == {"error": {"message": "fatal"}}
    assert len(reqs) == 4
    assert sleeps == [0.6, 1.1, 2.1]

    # Non-JSON 500 body parses to {}
    transport_non_json, _, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(500, text="Internal Server Error"),
        api_key=KEY,
    )
    with pytest.raises(ApiHttpError) as exc2:
        transport_non_json.call("videos_list", {"part": "id"})
    assert exc2.value.status == 500
    assert exc2.value.body == {}


def test_retry_transport_errors(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    # 1. ReadTimeout twice then 200
    count = 0

    def handler_timeout(req: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        if count <= 2:
            raise httpx.ReadTimeout("read timed out")
        return httpx.Response(200, json={"items": []})

    t1, reqs1, sleeps1 = make_transport(client_factory, handler_timeout, api_key=KEY)
    res = t1.call("videos_list", {"part": "id"})
    assert res == {"items": []}
    assert len(reqs1) == 3
    assert sleeps1 == [0.6, 1.1]

    # 2. Always ConnectError
    def handler_conn_err(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    t2, reqs2, sleeps2 = make_transport(
        client_factory,
        handler_conn_err,
        api_key=KEY,
        credentials=FakeCredentials(),
    )
    with pytest.raises(UpstreamError) as exc2:
        t2.call("videos_list", {"part": "id"})
    assert str(exc2.value) == "The request to YouTube failed after retries."
    assert KEY not in str(exc2.value) and KEY not in repr(exc2.value)
    assert TOK not in str(exc2.value) and TOK not in repr(exc2.value)
    assert exc2.value.__cause__ is None
    assert len(reqs2) == 4
    assert sleeps2 == [0.6, 1.1, 2.1]

    # 3. Always ConnectTimeout
    def handler_conn_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect timed out")

    t3, reqs3, _ = make_transport(client_factory, handler_conn_timeout, api_key=KEY)
    with pytest.raises(UpstreamError) as exc3:
        t3.call("videos_list", {"part": "id"})
    assert str(exc3.value) == "The request to YouTube failed after retries."
    assert len(reqs3) == 4
    assert exc3.value.__cause__ is None


def test_rate_limit_retry_after(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    cases: list[tuple[int, dict[str, str], dict[str, Any], list[float]]] = [
        # (status, headers, body, expected_sleeps)
        (429, {"Retry-After": "3"}, {}, [3.0]),
        (429, {"Retry-After": "100"}, {}, [30.0]),
        (429, {"Retry-After": "abc"}, {}, [0.6]),
        (429, {"Retry-After": "-4"}, {}, [0.6]),
        (429, {"Retry-After": "2.5"}, {}, [2.5]),
        (429, {"Retry-After": "nan"}, {}, [0.6]),
        (429, {"Retry-After": "inf"}, {}, [0.6]),
        (429, {}, {}, [0.6]),
        (403, {"Retry-After": "2"}, err("rateLimitExceeded"), [2.0]),
        (403, {}, err("userRateLimitExceeded"), [0.6]),
        (503, {"Retry-After": "9"}, {}, [0.6]),
    ]

    for status, headers, body, expected_sleeps in cases:
        attempt = 0

        def handler(
            req: httpx.Request,
            s: int = status,
            h: dict[str, str] = headers,
            b: dict[str, Any] = body,
        ) -> httpx.Response:
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                return httpx.Response(s, headers=h, json=b)
            return httpx.Response(200, json={"items": []})

        transport, _, sleeps = make_transport(client_factory, handler, api_key=KEY)
        res = transport.call("videos_list", {"part": "id"})
        assert res == {"items": []}
        assert sleeps == expected_sleeps


def test_rate_limit_exhausted(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    transport, reqs, sleeps = make_transport(
        client_factory,
        lambda r: httpx.Response(429, json=err("rateLimitExceeded"), headers={"Retry-After": "1"}),
        api_key=KEY,
    )

    with pytest.raises(ApiHttpError) as exc:
        transport.call("videos_list", {"part": "id"})
    assert exc.value.status == 429
    assert len(reqs) == 4
    assert len(sleeps) == 3
    assert translate_api_error(exc.value.status, exc.value.body).code == ErrorCode.RATE_LIMITED


def test_no_retry_4xx(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    cases = [
        (400, {}),
        (401, {}),
        (403, err("quotaExceeded")),
        (403, err("youtubeSignupRequired")),
        (404, {}),
    ]

    for status, body in cases:
        transport, reqs, sleeps = make_transport(
            client_factory,
            lambda r, s=status, b=body: httpx.Response(s, json=b),
            api_key=KEY,
        )
        with pytest.raises(ApiHttpError) as exc:
            transport.call("videos_list", {"part": "id"})
        assert exc.value.status == status
        assert exc.value.body == body
        assert len(reqs) == 1
        assert len(sleeps) == 0


def test_retry_max_setting(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    # 1. retry_max = 1
    t1, reqs1, sleeps1 = make_transport(
        client_factory,
        lambda r: httpx.Response(500, json={}),
        api_key=KEY,
        env={"YTMCP_LIMITS__RETRY_MAX": "1"},
    )
    with pytest.raises(ApiHttpError):
        t1.call("videos_list", {"part": "id"})
    assert len(reqs1) == 2
    assert len(sleeps1) == 1

    # 2. retry_max = 0
    t2, reqs2, sleeps2 = make_transport(
        client_factory,
        lambda r: httpx.Response(500, json={}),
        api_key=KEY,
        env={"YTMCP_LIMITS__RETRY_MAX": "0"},
    )
    with pytest.raises(ApiHttpError):
        t2.call("videos_list", {"part": "id"})
    assert len(reqs2) == 1
    assert len(sleeps2) == 0


def test_timeout_setting(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    observed_timeouts: list[Any] = []

    def handler(req: httpx.Request) -> httpx.Response:
        observed_timeouts.append(req.extensions.get("timeout"))
        return httpx.Response(200, json={"items": []})

    # Default settings: read timeout 15.0
    t_default, _, _ = make_transport(client_factory, handler, api_key=KEY)
    t_default.call("videos_list", {"part": "id"})
    assert observed_timeouts[0].get("read") == 15.0

    # env {"YTMCP_LIMITS__HTTP_TIMEOUT_S": "4"}: read timeout 4.0
    t_custom, _, _ = make_transport(
        client_factory,
        handler,
        api_key=KEY,
        env={"YTMCP_LIMITS__HTTP_TIMEOUT_S": "4"},
    )
    t_custom.call("videos_list", {"part": "id"})
    assert observed_timeouts[1].get("read") == 4.0


def test_no_secrets_in_errors(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    # Check 403 ApiHttpError
    t1, _, _ = make_transport(
        client_factory,
        lambda r: httpx.Response(403, json={"error": "denied"}),
        api_key=KEY,
    )
    with pytest.raises(ApiHttpError) as exc1:
        t1.call("videos_list", {"part": "id"})
    assert KEY not in str(exc1.value) and KEY not in repr(exc1.value)
    assert TOK not in str(exc1.value) and TOK not in repr(exc1.value)

    # Check transport exhaustion UpstreamError
    t2, _, _ = make_transport(
        client_factory,
        lambda r: (_ for _ in ()).throw(
            httpx.ConnectError(f"connection to {r.url} with {KEY} failed")
        ),
        api_key=KEY,
        credentials=FakeCredentials(),
    )
    with pytest.raises(UpstreamError) as exc2:
        t2.call("videos_list", {"part": "id"})
    err_str = str(exc2.value)
    err_repr = repr(exc2.value)
    assert KEY not in err_str and KEY not in err_repr
    assert TOK not in err_str and TOK not in err_repr
    assert "https://" not in err_str and "https://" not in err_repr
    assert exc2.value.__cause__ is None


def test_protocol_shape() -> None:
    client = httpx.Client()
    try:
        settings = load_settings()
        transport = LiveTransport(client, settings)
        assert callable(transport.call)
        assert callable(transport.post)
        assert isinstance(transport, ApiTransport)
    finally:
        client.close()


def test_request_isolation(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    captured: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(200, json={"items": []})

    creds = FakeCredentials()
    transport, _, _ = make_transport(
        client_factory,
        handler,
        api_key=KEY,
        credentials=creds,
    )

    params_api = {"part": "snippet", "id": "1"}
    params_api_copy = dict(params_api)
    transport.call("videos_list", params_api)
    assert params_api == params_api_copy

    params_oauth = {"part": "snippet", "mine": "true"}
    params_oauth_copy = dict(params_oauth)
    transport.call("subscriptions_list", params_oauth)
    assert params_oauth == params_oauth_copy

    assert len(captured) == 2

    # First request: API-key
    req1 = captured[0]
    q1 = parse_query_params(req1)
    assert q1["key"] == KEY
    assert "authorization" not in req1.headers

    # Second request: OAuth
    req2 = captured[1]
    q2 = parse_query_params(req2)
    assert "key" not in q2
    assert req2.headers["authorization"] == f"Bearer {TOK}"


def test_quota_recorder_failure(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    req_count = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal req_count
        req_count += 1
        return httpx.Response(200, json={"items": []})

    record_count = 0

    def fail_recorder(method: str, units: int) -> None:
        nonlocal record_count
        record_count += 1
        raise RuntimeError("quota database down")

    transport, _, sleeps = make_transport(
        client_factory,
        handler,
        api_key=KEY,
        quota_recorder=fail_recorder,
    )

    with pytest.raises(RuntimeError, match="quota database down"):
        transport.call("videos_list", {"part": "id"})

    assert req_count == 1
    assert record_count == 1
    assert len(sleeps) == 0


def test_query_parameter_conversion(
    client_factory: Callable[[Callable[[httpx.Request], httpx.Response]], httpx.Client],
) -> None:
    captured: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(200, json={"items": []})

    transport, _, _ = make_transport(client_factory, handler, api_key=KEY)

    params: dict[str, Any] = {
        "part": "snippet",
        "maxResults": 50,
        "boolTrue": True,
        "boolFalse": False,
        "strVal": "hello world",
    }
    params_copy = dict(params)

    transport.call("videos_list", params)
    assert params == params_copy
    assert len(captured) == 1

    query = parse_query_params(captured[0])
    assert query["part"] == "snippet"
    assert query["maxResults"] == "50"
    assert query["boolTrue"] == "true"
    assert query["boolFalse"] == "false"
    assert query["strVal"] == "hello world"
    assert query["key"] == KEY

    # Unsupported parameter values raise ValueError before HTTP request
    unsupported_cases = [
        {"badList": [1, 2]},
        {"badDict": {"a": 1}},
        {"badNone": None},
        {"badFloat": float("nan")},
        {"badInf": float("inf")},
    ]

    for bad in unsupported_cases:
        with pytest.raises(ValueError):
            transport.call("videos_list", bad)

    assert len(captured) == 1  # No additional requests made
