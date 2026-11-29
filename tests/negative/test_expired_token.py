"""Negative tests for OAuthManager token expiry and refresh failures."""

import sqlite3
from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import pytest

from ytmcp.errors import AuthRequired, ReauthRequired, UpstreamError
from ytmcp.infra import oauth
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.token_store import TokenStore

pytestmark = pytest.mark.negative

R: str = oauth.READONLY


class FakeKeyring:
    """In-memory keyring for testing."""

    def __init__(self) -> None:
        self._storage: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._storage.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._storage[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._storage.pop((service, username), None)


class FakeAuthoriser:
    """Deterministic authoriser for tests."""

    def __init__(
        self,
        clock: FakeClock,
        granted_scopes: tuple[str, ...] | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.clock = clock
        self.calls: list[tuple[str, ...]] = []
        self.n = 0
        self.granted_scopes = granted_scopes
        self.exc = exc

    def __call__(self, scopes: tuple[str, ...] | list[str]) -> oauth.AuthResult:
        self.calls.append(tuple(scopes))
        if self.exc is not None:
            raise self.exc
        self.n += 1
        scopes_to_grant = (
            self.granted_scopes
            if self.granted_scopes is not None
            else oauth.normalise_scopes(scopes)
        )
        return oauth.AuthResult(
            refresh_token=f"rt-{self.n}",
            access_token=f"at-{self.n}",
            expires_at=self.clock.now() + timedelta(hours=1),
            scopes=scopes_to_grant,
            account="default",
        )


class FakeRefresher:
    """Deterministic refresher for tests."""

    def __init__(
        self,
        clock: FakeClock,
        outcomes: list[oauth.RefreshResult | Exception] | None = None,
    ) -> None:
        self.clock = clock
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.n = 0
        self.outcomes = list(outcomes) if outcomes is not None else None

    def __call__(
        self,
        refresh_token: str,
        scopes: tuple[str, ...] | list[str],
    ) -> oauth.RefreshResult:
        self.calls.append((refresh_token, tuple(scopes)))
        self.n += 1
        if self.outcomes is not None and len(self.outcomes) > 0:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        return oauth.RefreshResult(
            access_token=f"at-refreshed-{self.n}",
            expires_at=self.clock.now() + timedelta(hours=1),
        )


@pytest.fixture
def db_conn(tmp_path) -> Generator[sqlite3.Connection, None, None]:
    conn = connect(tmp_path / "o.db")
    migrate(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))


@pytest.fixture
def fake_keyring() -> FakeKeyring:
    return FakeKeyring()


@pytest.fixture
def token_store(db_conn, tmp_path, fake_clock, fake_keyring) -> TokenStore:
    return TokenStore(
        db_conn,
        tmp_path / "data",
        fake_clock,
        keyring_module=fake_keyring,
        scrypt_n=2**10,
    )


def test_invalid_grant_once(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock, outcomes=[oauth.RefreshFailed("revoked")])
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    c1 = mgr.credentials([R])
    assert c1.access_token == "at-1"

    fake_clock.advance(3601)
    with pytest.raises(ReauthRequired) as exc_info:
        mgr.credentials([R])
    assert exc_info.value.code == "REAUTH_REQUIRED"
    assert exc_info.value.retryable is True
    assert len(ref.calls) == 1
    assert token_store.load() is None
    assert token_store.metadata() is None
    assert len(auth.calls) == 1


def test_next_call_starts_consent(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock, outcomes=[oauth.RefreshFailed("revoked")])
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    mgr.credentials([R])

    fake_clock.advance(3601)
    with pytest.raises(ReauthRequired):
        mgr.credentials([R])

    c2 = mgr.credentials([R])
    assert len(auth.calls) == 2
    assert auth.calls[1] == (R,)
    assert c2.access_token == "at-2"
    stored = token_store.load()
    assert stored is not None
    assert stored.refresh_token == "rt-2"


def test_non_interactive_after_failure(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock, outcomes=[oauth.RefreshFailed("revoked")])
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    mgr.credentials([R])

    fake_clock.advance(3601)
    with pytest.raises(ReauthRequired):
        mgr.credentials([R])

    with pytest.raises(AuthRequired):
        mgr.credentials([R], interactive=False)
    assert len(auth.calls) == 1


def test_transport_error_keeps_token(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(
        fake_clock,
        outcomes=[
            UpstreamError("upstream connection error"),
            oauth.RefreshResult("at-refreshed-2", fake_clock.now() + timedelta(hours=1)),
        ],
    )
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    c1 = mgr.credentials([R])
    assert c1.access_token == "at-1"

    fake_clock.advance(3601)
    with pytest.raises(UpstreamError):
        mgr.credentials([R])

    stored = token_store.load()
    assert stored is not None
    assert stored.refresh_token == "rt-1"

    c2 = mgr.credentials([R])
    assert c2.access_token == "at-refreshed-2"
    assert len(ref.calls) == 2


def test_consent_failure_saves_nothing(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth_auth_err = FakeAuthoriser(fake_clock, exc=AuthRequired("closed"))
    mgr1 = oauth.OAuthManager(token_store, fake_clock, authoriser=auth_auth_err)
    with pytest.raises(AuthRequired, match="closed"):
        mgr1.credentials([R])
    assert token_store.load() is None
    assert mgr1._cached_credentials is None

    auth_reauth_err = FakeAuthoriser(fake_clock, exc=ReauthRequired("denied"))
    mgr2 = oauth.OAuthManager(token_store, fake_clock, authoriser=auth_reauth_err)
    with pytest.raises(ReauthRequired, match="denied"):
        mgr2.credentials([R])
    assert token_store.load() is None
    assert mgr2._cached_credentials is None


def test_messages_have_no_secrets(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock, outcomes=[oauth.RefreshFailed("secret_rt_value revoked")])
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    mgr.credentials([R])

    fake_clock.advance(3601)
    with pytest.raises(ReauthRequired) as exc_info:
        mgr.credentials([R])
    msg = str(exc_info.value)
    assert "secret_rt_value" not in msg
    assert "at-1" not in msg
    assert "rt-1" not in msg


def test_cache_cleared_on_failure(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock, outcomes=[oauth.RefreshFailed("revoked")])
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    mgr.credentials([R])

    fake_clock.advance(3601)
    with pytest.raises(ReauthRequired):
        mgr.credentials([R])
    assert mgr._cached_credentials is None

    with pytest.raises(AuthRequired):
        mgr.credentials([R], interactive=False)


def test_deletion_failure_clears_cache(
    token_store: TokenStore, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock, outcomes=[oauth.RefreshFailed("revoked")])
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    mgr.credentials([R])
    assert mgr._cached_credentials is not None

    fake_clock.advance(3601)

    class DeletionError(RuntimeError):
        pass

    def fail_delete():
        raise DeletionError("disk failure during delete")

    monkeypatch.setattr(token_store, "delete", fail_delete)

    with pytest.raises(DeletionError, match="disk failure during delete"):
        mgr.credentials([R])

    assert mgr._cached_credentials is None
    stored = token_store.load()
    assert stored is not None
    assert stored.refresh_token == "rt-1"
