"""Unit tests for ytmcp.infra.oauth helpers."""

import os
import subprocess
import sys
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest

from ytmcp.errors import AuthRequired, ReauthRequired, UpstreamError
from ytmcp.infra.oauth import (
    ALLOWED_SCOPES,
    AUTH_URI,
    DEFAULT_ACCOUNT,
    READONLY,
    TOKEN_URI,
    WRITE,
    AuthResult,
    AuthStatus,
    Credentials,
    GoogleRefreshError,
    GoogleTransportError,
    RefreshFailed,
    RefreshResult,
    build_default_authoriser,
    build_default_refresher,
    normalise_scopes,
    read_client_credentials,
    satisfies,
    to_utc,
)

pytestmark = pytest.mark.unit

SECRET_AT = "at-" + "SECRET" + "-access"
SECRET_RT = "rt-" + "SECRET" + "-refresh"


def test_scope_constants() -> None:
    assert READONLY == "https://www.googleapis.com/auth/youtube.readonly"
    assert WRITE == "https://www.googleapis.com/auth/youtube"
    assert ALLOWED_SCOPES == frozenset({READONLY, WRITE})


def test_normalise_scopes() -> None:
    assert normalise_scopes([READONLY]) == (READONLY,)
    assert normalise_scopes([WRITE, READONLY, WRITE]) == (WRITE, READONLY)
    assert normalise_scopes((READONLY, WRITE)) == (WRITE, READONLY)
    assert normalise_scopes({READONLY}) == (READONLY,)

    invalid_inputs = [
        [],
        "abc",
        [READONLY, "bogus"],
        ["https://www.googleapis.com/auth/drive"],
        [5],
        None,
    ]
    for bad in invalid_inputs:
        with pytest.raises(ValueError):
            normalise_scopes(bad)


def test_satisfies_table() -> None:
    r = READONLY
    w = WRITE

    cases = [
        ({r}, {r}, True),
        ({w}, {r}, True),
        ({r}, {w}, False),
        ({r, w}, {r, w}, True),
        (set(), {r}, False),
        ({w}, {w}, True),
        ({r}, {r, w}, False),
        ({r}, set(), True),
    ]

    for granted, requested, expected in cases:
        assert satisfies(granted, requested) is expected, f"Failed for {granted=}, {requested=}"


def test_to_utc() -> None:
    naive = datetime(2026, 1, 15, 13, 0)
    res_naive = to_utc(naive)
    assert res_naive == datetime(2026, 1, 15, 13, 0, tzinfo=UTC)
    assert res_naive.tzinfo == UTC

    tz_plus_530 = timezone(timedelta(hours=5, minutes=30))
    aware = datetime(2026, 1, 15, 18, 30, tzinfo=tz_plus_530)
    res_aware = to_utc(aware)
    assert res_aware == datetime(2026, 1, 15, 13, 0, tzinfo=UTC)

    with pytest.raises(ValueError):
        to_utc(None)  # type: ignore[arg-type]


def test_dataclass_secrets() -> None:
    dt = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)

    creds = Credentials(access_token=SECRET_AT, expires_at=dt, scopes=(READONLY,))
    assert SECRET_AT not in repr(creds)
    assert SECRET_AT not in str(creds)
    with pytest.raises(FrozenInstanceError):
        creds.access_token = "new"  # type: ignore[misc]

    auth_res = AuthResult(
        refresh_token=SECRET_RT,
        access_token=SECRET_AT,
        expires_at=dt,
        scopes=(READONLY,),
        account="acct",
    )
    assert SECRET_RT not in repr(auth_res)
    assert SECRET_RT not in str(auth_res)
    assert SECRET_AT not in repr(auth_res)
    assert SECRET_AT not in str(auth_res)
    with pytest.raises(FrozenInstanceError):
        auth_res.refresh_token = "new"  # type: ignore[misc]

    ref_res = RefreshResult(access_token=SECRET_AT, expires_at=dt)
    assert SECRET_AT not in repr(ref_res)
    assert SECRET_AT not in str(ref_res)
    with pytest.raises(FrozenInstanceError):
        ref_res.access_token = "new"  # type: ignore[misc]

    status = AuthStatus(has_token=True, scopes=(READONLY,), expires_at=dt)
    with pytest.raises(FrozenInstanceError):
        status.has_token = False  # type: ignore[misc]


def test_client_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    cid = "test-cid"
    csec = "test-secret"
    valid_env = {"YT_CLIENT_ID": cid, "YT_CLIENT_SECRET": csec}
    assert read_client_credentials(valid_env) == (cid, csec)

    bad_envs = [
        {},
        {"YT_CLIENT_ID": cid},
        {"YT_CLIENT_SECRET": csec},
        {"YT_CLIENT_ID": "", "YT_CLIENT_SECRET": csec},
        {"YT_CLIENT_ID": "   ", "YT_CLIENT_SECRET": csec},
        {"YT_CLIENT_ID": cid, "YT_CLIENT_SECRET": ""},
        {"YT_CLIENT_ID": cid, "YT_CLIENT_SECRET": "   \t"},
    ]
    for bad in bad_envs:
        with pytest.raises(AuthRequired) as exc_info:
            read_client_credentials(bad)
        msg = str(exc_info.value)
        assert "YT_CLIENT_ID" in msg
        assert "YT_CLIENT_SECRET" in msg
        assert "Desktop app" in msg

    monkeypatch.setenv("YT_CLIENT_ID", cid)
    monkeypatch.setenv("YT_CLIENT_SECRET", csec)
    assert read_client_credentials() == (cid, csec)


def test_authoriser_arguments(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recorded_flow: dict[str, object] = {}
    recorded_server: dict[str, object] = {}

    class FakeCreds:
        def __init__(self) -> None:
            self.token = SECRET_AT
            self.refresh_token = SECRET_RT
            self.expiry = datetime(2026, 1, 15, 13, 0)
            self.scopes = [READONLY]

    class FakeFlow:
        def run_local_server(self, **kwargs: object) -> FakeCreds:
            recorded_server.update(kwargs)
            prompt_msg = str(kwargs.get("authorization_prompt_message", ""))
            print(prompt_msg.format(url="https://auth.example/consent"))
            return FakeCreds()

    def fake_make_flow(
        client_config: dict[str, object], scopes: list[str], **kwargs: object
    ) -> FakeFlow:
        recorded_flow["client_config"] = client_config
        recorded_flow["scopes"] = scopes
        recorded_flow["kwargs"] = kwargs
        return FakeFlow()

    monkeypatch.setattr("ytmcp.infra.oauth._make_flow", fake_make_flow)

    authorise = build_default_authoriser("cid", "csecret")
    result = authorise([READONLY])

    assert isinstance(result, AuthResult)
    assert result.refresh_token == SECRET_RT
    assert result.access_token == SECRET_AT
    assert result.expires_at == datetime(2026, 1, 15, 13, 0, tzinfo=UTC)
    assert result.scopes == (READONLY,)
    assert result.account == DEFAULT_ACCOUNT

    expected_installed = {
        "client_id": "cid",
        "client_secret": "csecret",
        "auth_uri": AUTH_URI,
        "token_uri": TOKEN_URI,
        "redirect_uris": ["http://localhost"],
    }
    assert recorded_flow["client_config"] == {"installed": expected_installed}
    assert recorded_flow["scopes"] == [READONLY]
    assert recorded_flow["kwargs"] == {"autogenerate_code_verifier": True}

    assert recorded_server["host"] == "127.0.0.1"
    assert recorded_server["port"] == 0
    assert recorded_server["open_browser"] is True
    assert recorded_server["access_type"] == "offline"
    assert recorded_server["prompt"] == "consent"
    assert recorded_server["include_granted_scopes"] == "true"
    assert (
        isinstance(recorded_server["success_message"], str) and recorded_server["success_message"]
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert READONLY in captured.err
    assert "https://auth.example/consent" in captured.err


def test_authoriser_scopes_from_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeCreds:
        def __init__(self, scopes: list[str] | None) -> None:
            self.token = SECRET_AT
            self.refresh_token = SECRET_RT
            self.expiry = datetime(2026, 1, 15, 13, 0)
            self.scopes = scopes

    class FakeFlow:
        def __init__(self, scopes: list[str] | None) -> None:
            self._scopes = scopes

        def run_local_server(self, **kwargs: object) -> FakeCreds:
            return FakeCreds(self._scopes)

    # 1. Reported [WRITE, READONLY]
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_flow",
        lambda *args, **kwargs: FakeFlow([WRITE, READONLY]),
    )
    authorise = build_default_authoriser("cid", "csecret")
    res1 = authorise([READONLY])
    assert res1.scopes == (WRITE, READONLY)

    # 2. Reported None
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_flow",
        lambda *args, **kwargs: FakeFlow(None),
    )
    res2 = authorise([READONLY])
    assert res2.scopes == (READONLY,)


def test_authoriser_accepts_extra_scopes_from_google(monkeypatch: pytest.MonkeyPatch) -> None:
    """oauthlib raises Warning("Scope has changed") unless relaxed; earlier grants add scopes."""
    monkeypatch.delenv("OAUTHLIB_RELAX_TOKEN_SCOPE", raising=False)
    seen: list[str | None] = []

    class Creds:
        token = SECRET_AT
        refresh_token = SECRET_RT
        expiry = datetime(2026, 1, 15, 13, 0)
        scopes = [READONLY, WRITE]

    class Flow:
        def run_local_server(self, **kwargs: object) -> Creds:
            seen.append(os.environ.get("OAUTHLIB_RELAX_TOKEN_SCOPE"))
            return Creds()

    monkeypatch.setattr("ytmcp.infra.oauth._make_flow", lambda *a, **k: Flow())
    result = build_default_authoriser("cid", "csecret")([READONLY])
    assert seen == ["1"]
    assert set(result.scopes) == {READONLY, WRITE}


class _IncompleteCreds:
    def __init__(self, token: str | None, refresh_token: str | None) -> None:
        self.token = token
        self.refresh_token = refresh_token
        self.expiry = datetime(2026, 1, 15, 13, 0)
        self.scopes = [READONLY]


class _FlowReturningIncomplete:
    def __init__(self, token: str | None, refresh_token: str | None) -> None:
        self.token = token
        self.refresh_token = refresh_token

    def run_local_server(self, **kwargs: object) -> _IncompleteCreds:
        return _IncompleteCreds(self.token, self.refresh_token)


class _MalformedCreds:
    def __init__(self, expiry: object, scopes: object) -> None:
        self.token = SECRET_AT
        self.refresh_token = SECRET_RT
        self.expiry = expiry
        self.scopes = scopes


class _FlowReturningMalformed:
    def __init__(self, expiry: object, scopes: object) -> None:
        self.expiry = expiry
        self.scopes = scopes

    def run_local_server(self, **kwargs: object) -> _MalformedCreds:
        return _MalformedCreds(self.expiry, self.scopes)


def _check_incomplete_tokens(monkeypatch: pytest.MonkeyPatch, authorise) -> None:
    for tok, rtok in [(None, SECRET_RT), (SECRET_AT, None), (SECRET_AT, "")]:
        monkeypatch.setattr(
            "ytmcp.infra.oauth._make_flow",
            lambda *args, tok=tok, rtok=rtok, **kwargs: _FlowReturningIncomplete(tok, rtok),
        )
        with pytest.raises(ReauthRequired) as exc_info:
            authorise([READONLY])
        assert "Google did not return a refresh token; authorise again" in str(exc_info.value)


def _check_malformed_creds(monkeypatch: pytest.MonkeyPatch, authorise) -> None:
    for bad_exp in [None, "invalid-date", 12345]:
        monkeypatch.setattr(
            "ytmcp.infra.oauth._make_flow",
            lambda *args, bad_exp=bad_exp, **kwargs: _FlowReturningMalformed(bad_exp, [READONLY]),
        )
        with pytest.raises(ReauthRequired):
            authorise([READONLY])

    for bad_scopes in ["not-a-list", [123], ["invalid-scope"]]:
        monkeypatch.setattr(
            "ytmcp.infra.oauth._make_flow",
            lambda *args, bad_scopes=bad_scopes, **kwargs: _FlowReturningMalformed(
                datetime(2026, 1, 15, 13, 0), bad_scopes
            ),
        )
        with pytest.raises(ReauthRequired):
            authorise([READONLY])


def test_authoriser_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Invalid scopes before flow construction
    authorise = build_default_authoriser("cid", "csecret")
    with pytest.raises(ValueError):
        authorise(["bogus"])

    # 2. Token None, refresh_token None, refresh_token empty
    _check_incomplete_tokens(monkeypatch, authorise)

    # 3. Flow raising exception
    class RaisingFlow:
        def run_local_server(self, **kwargs: object) -> object:
            raise RuntimeError("code=" + "SECRETCODE")

    monkeypatch.setattr("ytmcp.infra.oauth._make_flow", lambda *args, **kwargs: RaisingFlow())
    with pytest.raises(AuthRequired) as exc_info:
        authorise([READONLY])
    assert str(exc_info.value) == "Authorisation was not completed (RuntimeError)."
    assert "SECRETCODE" not in str(exc_info.value)

    # 4. Malformed returned expiry or scopes
    _check_malformed_creds(monkeypatch, authorise)


def test_refresher_success(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded_kwargs: dict[str, object] = {}
    recorded_request: list[object] = []
    sentinel_req = object()

    class FakeGoogleCreds:
        def __init__(self, **kwargs: object) -> None:
            recorded_kwargs.update(kwargs)
            self.token: str | None = None
            self.expiry: datetime | None = None

        def refresh(self, request: object) -> None:
            recorded_request.append(request)
            self.token = "new-" + "at"
            self.expiry = datetime(2026, 1, 15, 14, 0)

    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_credentials",
        lambda **kwargs: FakeGoogleCreds(**kwargs),
    )
    monkeypatch.setattr("ytmcp.infra.oauth._make_request", lambda: sentinel_req)

    refresh = build_default_refresher("cid", "csecret")
    result = refresh(SECRET_RT, [READONLY])

    assert isinstance(result, RefreshResult)
    assert result.access_token == "new-at"
    assert result.expires_at == datetime(2026, 1, 15, 14, 0, tzinfo=UTC)

    expected_kwargs = {
        "token": None,
        "refresh_token": SECRET_RT,
        "token_uri": TOKEN_URI,
        "client_id": "cid",
        "client_secret": "csecret",
        "scopes": [READONLY],
    }
    assert recorded_kwargs == expected_kwargs
    assert recorded_request == [sentinel_req]


def test_refresher_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingCreds:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc
            self.token: str | None = None
            self.expiry: datetime | None = None

        def refresh(self, request: object) -> None:
            raise self._exc

    refresh = build_default_refresher("cid", "csecret")

    # 1. RefreshError with invalid_grant evidence -> RefreshFailed
    exc_invalid_grant = GoogleRefreshError("failed: invalid_grant", {"error": "invalid_grant"})
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_credentials",
        lambda **kwargs: FailingCreds(exc_invalid_grant),
    )
    with pytest.raises(RefreshFailed) as exc_info:
        refresh(SECRET_RT, [READONLY])
    assert SECRET_RT not in str(exc_info.value)
    assert "invalid_grant" not in str(exc_info.value)

    # 2. Synthetic RefreshError with explicit HTTP 401 status on a custom wrapper -> RefreshFailed
    # Note: This tests a custom wrapper explicitly exposing status_code (or response.status_code),
    # not the standard Google Auth RefreshError construction path.
    exc_401 = GoogleRefreshError("failed: 401 Unauthorized")
    exc_401.status_code = 401
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_credentials",
        lambda **kwargs: FailingCreds(exc_401),
    )
    with pytest.raises(RefreshFailed) as exc_info:
        refresh(SECRET_RT, [READONLY])
    assert SECRET_RT not in str(exc_info.value)

    # 3. RefreshError with other error (e.g. unauthorized_client) -> UpstreamError
    exc_other = GoogleRefreshError("failed: unauthorized_client", {"error": "unauthorized_client"})
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_credentials",
        lambda **kwargs: FailingCreds(exc_other),
    )
    with pytest.raises(UpstreamError) as exc_info:
        refresh(SECRET_RT, [READONLY])
    assert SECRET_RT not in str(exc_info.value)
    assert "unauthorized_client" not in str(exc_info.value)

    # 3b. Regression: RefreshError with application-level {"code": 401}
    # must NOT be treated as HTTP status
    exc_app_code = GoogleRefreshError(
        "failed: unauthorized_client",
        {"code": 401, "error": "unauthorized_client"},
    )
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_credentials",
        lambda **kwargs: FailingCreds(exc_app_code),
    )
    with pytest.raises(UpstreamError) as exc_info:
        refresh(SECRET_RT, [READONLY])
    assert SECRET_RT not in str(exc_info.value)
    assert "unauthorized_client" not in str(exc_info.value)

    # 4. TransportError -> UpstreamError without secret leakage
    secret_part = "SECRETPART"
    exc_transport = GoogleTransportError("net " + secret_part)
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_credentials",
        lambda **kwargs: FailingCreds(exc_transport),
    )
    with pytest.raises(UpstreamError) as exc_info:
        refresh(SECRET_RT, [READONLY])
    assert secret_part not in str(exc_info.value)

    # 5. ValueError -> UpstreamError
    monkeypatch.setattr(
        "ytmcp.infra.oauth._make_credentials",
        lambda **kwargs: FailingCreds(ValueError("bad value")),
    )
    with pytest.raises(UpstreamError) as exc_info:
        refresh(SECRET_RT, [READONLY])
    assert "bad value" not in str(exc_info.value)

    # 6. Missing / empty token or invalid expiry -> UpstreamError
    class BadTokenCreds:
        def __init__(self, token: str | None, expiry: object) -> None:
            self.token = token
            self.expiry = expiry

        def refresh(self, request: object) -> None:
            pass

    for bad_tok in [None, ""]:
        monkeypatch.setattr(
            "ytmcp.infra.oauth._make_credentials",
            lambda *args, bad_tok=bad_tok, **kwargs: BadTokenCreds(
                bad_tok, datetime(2026, 1, 15, 14, 0)
            ),
        )
        with pytest.raises(UpstreamError):
            refresh(SECRET_RT, [READONLY])

    for bad_exp in [None, "not-a-date"]:
        monkeypatch.setattr(
            "ytmcp.infra.oauth._make_credentials",
            lambda *args, bad_exp=bad_exp, **kwargs: BadTokenCreds("valid-token", bad_exp),
        )
        with pytest.raises(UpstreamError):
            refresh(SECRET_RT, [READONLY])


def test_refresher_realistic_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test refresher using real Google Auth Credentials with mocked HTTP transport."""
    import json

    class FakeResponse:
        def __init__(
            self,
            status: int,
            data: bytes,
            headers: dict[str, str] | None = None,
        ) -> None:
            self.status = status
            self.data = data
            self.headers = headers or {"Content-Type": "application/json"}

    # Realistic case A: HTTP 400 with invalid_grant -> RefreshFailed
    desc_a = "synthetic rejected refresh token"
    body_a = json.dumps({"error": "invalid_grant", "error_description": desc_a}).encode("utf-8")

    def transport_invalid_grant(
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        **kwargs: object,
    ) -> FakeResponse:
        return FakeResponse(400, body_a)

    monkeypatch.setattr("ytmcp.infra.oauth._make_request", lambda: transport_invalid_grant)
    refresher = build_default_refresher("fake-cid", "fake-csecret")

    with pytest.raises(RefreshFailed) as exc_a:
        refresher(SECRET_RT, [READONLY])
    msg_a = str(exc_a.value)
    assert SECRET_RT not in msg_a
    assert desc_a not in msg_a
    assert "invalid_grant" not in msg_a

    # Realistic case B: HTTP 401 with invalid_client -> UpstreamError (NOT RefreshFailed)
    # The HTTP 401 status is discarded by Google Auth; the structured error body
    # {"error": "invalid_client"} is preserved, so it must not be misclassified as RefreshFailed.
    desc_b = "synthetic client authentication failure"
    body_b = json.dumps({"error": "invalid_client", "error_description": desc_b}).encode("utf-8")

    def transport_invalid_client(
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        **kwargs: object,
    ) -> FakeResponse:
        return FakeResponse(401, body_b)

    monkeypatch.setattr("ytmcp.infra.oauth._make_request", lambda: transport_invalid_client)

    with pytest.raises(UpstreamError) as exc_b:
        refresher(SECRET_RT, [READONLY])
    msg_b = str(exc_b.value)
    assert SECRET_RT not in msg_b
    assert desc_b not in msg_b
    assert "invalid_client" not in msg_b


def test_no_stdout_in_module() -> None:
    # A fresh interpreter, not importlib.reload: reloading replaced AuthResult for every later
    # test in the same process, which broke mutmut's repeated in-process pytest runs (H2).
    done = subprocess.run(
        [sys.executable, "-c", "import ytmcp.infra.oauth"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout == ""
