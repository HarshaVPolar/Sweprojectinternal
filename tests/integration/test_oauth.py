"""Integration tests for OAuthManager."""

import sqlite3
from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import pytest

from ytmcp.errors import AuthRequired, UpstreamError
from ytmcp.infra import oauth
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.token_store import TokenStore

pytestmark = pytest.mark.integration

R: str = oauth.READONLY
W: str = oauth.WRITE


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


def test_read_scope_only(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    creds = mgr.credentials([R])
    assert auth.calls == [(R,)]
    assert creds.scopes == (R,)
    assert creds.access_token == "at-1"
    stored = token_store.load()
    assert stored is not None
    assert stored.scopes == (R,)


def test_write_scope_exact(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    creds = mgr.credentials([W])
    assert auth.calls == [(W,)]
    assert creds.scopes == (W,)


def test_valid_cached(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    c1 = mgr.credentials([R])
    c2 = mgr.credentials([R])
    assert c1.access_token == c2.access_token
    assert len(auth.calls) == 1
    assert len(ref.calls) == 0


def test_refresh_after_expiry(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    c1 = mgr.credentials([R])
    assert c1.access_token == "at-1"
    fake_clock.advance(3601)
    c2 = mgr.credentials([R])
    assert c2.access_token == "at-refreshed-1"
    assert ref.calls == [("rt-1", (R,))]
    assert len(auth.calls) == 1
    c3 = mgr.credentials([R])
    assert c3.access_token == "at-refreshed-1"
    assert len(ref.calls) == 1


def test_refresh_margin(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(
        token_store,
        fake_clock,
        authoriser=auth,
        refresher=ref,
        refresh_margin_s=60,
    )
    c1 = mgr.credentials([R])
    assert c1.access_token == "at-1"
    fake_clock.advance(3540)
    c2 = mgr.credentials([R])
    assert c2.access_token == "at-refreshed-1"
    assert len(ref.calls) == 1

    fake_clock.set(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    token_store.delete()
    auth2 = FakeAuthoriser(fake_clock)
    ref2 = FakeRefresher(fake_clock)
    mgr2 = oauth.OAuthManager(
        token_store,
        fake_clock,
        authoriser=auth2,
        refresher=ref2,
        refresh_margin_s=60,
    )
    c3 = mgr2.credentials([R])
    assert c3.access_token == "at-1"
    fake_clock.advance(3539)
    c4 = mgr2.credentials([R])
    assert c4.access_token == "at-1"
    assert len(ref2.calls) == 0


def test_incremental_upgrade(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    c1 = mgr.credentials([R])
    assert c1.scopes == (R,)
    c2 = mgr.credentials([W])
    assert auth.calls == [(R,), tuple(sorted([R, W]))]
    assert c2.scopes == tuple(sorted([R, W]))
    assert c2.access_token == "at-2"
    stored = token_store.load()
    assert stored is not None
    assert stored.scopes == tuple(sorted([R, W]))
    c3 = mgr.credentials([R])
    c4 = mgr.credentials([W])
    assert len(auth.calls) == 2
    assert c3.access_token == "at-2"
    assert c4.access_token == "at-2"


def test_write_implies_read(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    c1 = mgr.credentials([W])
    assert c1.scopes == (W,)
    c2 = mgr.credentials([R])
    assert len(auth.calls) == 1
    assert c2.scopes == (W,)


def test_non_interactive(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    with pytest.raises(AuthRequired):
        mgr.credentials([R], interactive=False)
    assert len(auth.calls) == 0
    mgr.credentials([R], interactive=True)
    assert len(auth.calls) == 1
    with pytest.raises(AuthRequired):
        mgr.credentials([W], interactive=False)
    assert len(auth.calls) == 1
    c = mgr.credentials([R], interactive=False)
    assert c.access_token == "at-1"


def test_invalid_scopes(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    for bad in [[], ["bogus"], "abc"]:
        with pytest.raises(ValueError):
            mgr.credentials(bad)  # type: ignore[arg-type]
    assert len(auth.calls) == 0
    assert token_store.load() is None


def test_scope_not_granted(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock, granted_scopes=(R,))
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    with pytest.raises(AuthRequired, match="not granted"):
        mgr.credentials([W])
    stored = token_store.load()
    assert stored is not None
    assert stored.scopes == (R,)


def test_refresher_gets_stored_scopes(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    mgr.credentials([R])
    mgr.credentials([W])
    fake_clock.advance(3601)
    mgr.credentials([R])
    assert ref.calls == [("rt-2", tuple(sorted([R, W])))]


def test_auth_status(
    token_store: TokenStore, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    s0 = mgr.auth_status()
    assert s0 == oauth.AuthStatus(has_token=False, scopes=(), expires_at=None)

    creds = mgr.credentials([R])

    def fail_load():
        raise AssertionError("store.load() should not be called")

    monkeypatch.setattr(token_store, "load", fail_load)

    s1 = mgr.auth_status()
    assert s1.has_token is True
    assert s1.scopes == (R,)
    assert s1.expires_at == datetime(2026, 1, 22, 12, 0, tzinfo=UTC)

    assert "at-" not in repr(s1) and "at-" not in str(s1)
    assert "at-" not in repr(creds) and "at-" not in str(creds)


def test_expiry_warning(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    assert mgr.expiry_warning() is None

    mgr.credentials([R])
    fake_clock.advance(5 * 86400 + 23 * 3600)
    assert mgr.expiry_warning() is None

    fake_clock.advance(3600)
    w6 = mgr.expiry_warning()
    assert w6 is not None
    assert "6 days" in w6
    assert "7 days" in w6
    assert "at-" not in w6 and "rt-" not in w6

    fake_clock.advance(12 * 3600)
    w6_5 = mgr.expiry_warning()
    assert w6_5 is not None
    assert "6 days" in w6_5

    mgr2 = oauth.OAuthManager(
        token_store,
        fake_clock,
        authoriser=auth,
        refresher=ref,
        warn_days=2,
    )
    fake_clock.set(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    token_store.save("default", "rt-x", [R])
    fake_clock.advance(86400 + 23 * 3600)
    assert mgr2.expiry_warning() is None
    fake_clock.advance(3600)
    w2 = mgr2.expiry_warning()
    assert w2 is not None
    assert "2 days" in w2


def test_default_factories_need_client(
    token_store: TokenStore, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("YT_CLIENT_ID", raising=False)
    monkeypatch.delenv("YT_CLIENT_SECRET", raising=False)
    mgr = oauth.OAuthManager(token_store, fake_clock)
    with pytest.raises(AuthRequired) as exc_info:
        mgr.credentials([R])
    msg = str(exc_info.value)
    assert "YT_CLIENT_ID" in msg and "YT_CLIENT_SECRET" in msg

    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr_fake = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    creds = mgr_fake.credentials([R])
    assert creds.access_token == "at-1"


def test_invalid_warn_days(token_store: TokenStore, fake_clock: FakeClock) -> None:
    with pytest.raises(ValueError):
        oauth.OAuthManager(token_store, fake_clock, warn_days=0)
    with pytest.raises(ValueError):
        oauth.OAuthManager(token_store, fake_clock, warn_days=-1)


def test_invalid_refresh_margin(token_store: TokenStore, fake_clock: FakeClock) -> None:
    with pytest.raises(ValueError):
        oauth.OAuthManager(token_store, fake_clock, refresh_margin_s=-1)
    mgr = oauth.OAuthManager(token_store, fake_clock, refresh_margin_s=0)
    assert mgr._refresh_margin_s == 0


def test_partial_incremental_grant(token_store: TokenStore, fake_clock: FakeClock) -> None:
    token_store.save("default", "rt-1", [R])
    auth = FakeAuthoriser(fake_clock, granted_scopes=(R,))
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    with pytest.raises(AuthRequired, match="not granted"):
        mgr.credentials([W])
    assert auth.calls == [tuple(sorted([R, W]))]
    stored = token_store.load()
    assert stored is not None
    assert stored.scopes == (R,)
    assert mgr._cached_credentials is not None
    assert mgr._cached_credentials.scopes == (R,)


def test_lazy_default_refresher(
    token_store: TokenStore, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = FakeAuthoriser(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth)
    token_store.save("default", "rt-1", [R])
    fake_clock.advance(3601)

    monkeypatch.delenv("YT_CLIENT_ID", raising=False)
    monkeypatch.delenv("YT_CLIENT_SECRET", raising=False)
    with pytest.raises(AuthRequired) as exc_info:
        mgr.credentials([R])
    assert "YT_CLIENT_ID" in str(exc_info.value)
    assert "YT_CLIENT_SECRET" in str(exc_info.value)

    monkeypatch.setenv("YT_CLIENT_ID", "mock-client-id")
    monkeypatch.setenv("YT_CLIENT_SECRET", "mock-client-secret")
    called_refresher = False

    def fake_build_refresher(cid: str, csec: str):
        nonlocal called_refresher
        called_refresher = True
        assert cid == "mock-client-id"
        assert csec == "mock-client-secret"
        return lambda rt, scopes: oauth.RefreshResult(
            "at-mock-refreshed", fake_clock.now() + timedelta(hours=1)
        )

    monkeypatch.setattr("ytmcp.infra.oauth.build_default_refresher", fake_build_refresher)
    mgr_with_client = oauth.OAuthManager(token_store, fake_clock, authoriser=auth)
    c = mgr_with_client.credentials([R])
    assert called_refresher is True
    assert c.access_token == "at-mock-refreshed"


def test_lazy_factory_not_built_for_cache(
    token_store: TokenStore, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = FakeAuthoriser(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth)
    c1 = mgr.credentials([R])
    assert c1.access_token == "at-1"

    monkeypatch.delenv("YT_CLIENT_ID", raising=False)
    monkeypatch.delenv("YT_CLIENT_SECRET", raising=False)

    def fail_build(*args, **kwargs):
        raise AssertionError("Should not build default factory for cache")

    monkeypatch.setattr("ytmcp.infra.oauth.build_default_refresher", fail_build)

    c2 = mgr.credentials([R])
    assert c2.access_token == "at-1"


def test_partial_constructor_credentials(
    token_store: TokenStore, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    mgr = oauth.OAuthManager(token_store, fake_clock, client_id="cid-1", client_secret="csec-1")
    assert mgr._resolve_client_credentials() == ("cid-1", "csec-1")

    monkeypatch.setenv("YT_CLIENT_SECRET", "csec-env")
    mgr2 = oauth.OAuthManager(token_store, fake_clock, client_id="cid-2")
    assert mgr2._resolve_client_credentials() == ("cid-2", "csec-env")

    monkeypatch.delenv("YT_CLIENT_SECRET", raising=False)
    mgr3 = oauth.OAuthManager(token_store, fake_clock, client_id="cid-3")
    with pytest.raises(AuthRequired):
        mgr3._resolve_client_credentials()

    monkeypatch.setenv("YT_CLIENT_ID", "   ")
    monkeypatch.setenv("YT_CLIENT_SECRET", "csec-valid")
    mgr4 = oauth.OAuthManager(token_store, fake_clock, client_id="   ")
    with pytest.raises(AuthRequired):
        mgr4._resolve_client_credentials()

    mgr5 = oauth.OAuthManager(
        token_store, fake_clock, client_id=" id_with_space ", client_secret=" sec "
    )
    assert mgr5._resolve_client_credentials() == (" id_with_space ", " sec ")


def test_cache_replaced_after_consent(token_store: TokenStore, fake_clock: FakeClock) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(fake_clock)
    mgr = oauth.OAuthManager(token_store, fake_clock, authoriser=auth, refresher=ref)
    c1 = mgr.credentials([R])
    assert c1.access_token == "at-1"
    c2 = mgr.credentials([W])
    assert c2.access_token == "at-2"
    c3 = mgr.credentials([R])
    assert c3.access_token == "at-2"


def test_upstream_failure_does_not_return_stale_cache(
    token_store: TokenStore, fake_clock: FakeClock
) -> None:
    auth = FakeAuthoriser(fake_clock)
    ref = FakeRefresher(
        fake_clock,
        outcomes=[
            UpstreamError("network down"),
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
    assert token_store.metadata() is not None

    c2 = mgr.credentials([R])
    assert c2.access_token == "at-refreshed-2"
