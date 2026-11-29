"""Security tests for ytmcp.infra.token_store."""

import hashlib
import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import keyring.errors
import pytest

from ytmcp.errors import AuthRequired, ReauthRequired
from ytmcp.infra.clock import FakeClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.token_store import (
    FILE_NAME,
    KEYRING_USER,
    MAGIC,
    PASSPHRASE_ENV,
    SCRYPT_N,
    SERVICE,
    TOKEN_LIFETIME,
    StoredToken,
    TokenMeta,
    TokenStore,
)

pytestmark = pytest.mark.security

TOKEN = "rt-" + "x" * 5 + "-secret-value"
PASS = "correct " + "horse"
SCOPES = ["https://www.googleapis.com/auth/youtube.readonly"]


class FakeKeyring:
    """In-memory keyring test double."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.store:
            raise keyring.errors.PasswordDeleteError("Password not found")
        del self.store[(service, username)]


class FailingKeyring:
    """Keyring double simulating environment with no keyring available."""

    def get_password(self, service: str, username: str) -> str | None:
        raise keyring.errors.NoKeyringError("No keyring available")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise keyring.errors.NoKeyringError("No keyring available")

    def delete_password(self, service: str, username: str) -> None:
        raise keyring.errors.NoKeyringError("No keyring available")


class SetFailKeyring:
    """Keyring double where probe succeeds but set_password fails."""

    def get_password(self, service: str, username: str) -> str | None:
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        raise keyring.errors.KeyringError("Keyring write failed")

    def delete_password(self, service: str, username: str) -> None:
        pass


class LoadFailKeyring:
    """Keyring double where probe succeeds but retrieving default password fails."""

    def __init__(self, inner: FakeKeyring | None = None) -> None:
        self.inner = inner

    def get_password(self, service: str, username: str) -> str | None:
        if username == "__probe__":
            return None
        raise keyring.errors.KeyringError("Keyring read failed")

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.inner is not None:
            self.inner.set_password(service, username, password)

    def delete_password(self, service: str, username: str) -> None:
        if self.inner is not None:
            self.inner.delete_password(service, username)


class RaisingKeyring:
    """Keyring double that raises if any method is called."""

    def get_password(self, service: str, username: str) -> str | None:
        raise AssertionError("Keyring method called unexpectedly")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise AssertionError("Keyring method called unexpectedly")

    def delete_password(self, service: str, username: str) -> None:
        raise AssertionError("Keyring method called unexpectedly")


@pytest.fixture
def store_fixture(tmp_path: Path):
    db_path = tmp_path / "t.db"
    conn = connect(db_path)
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"
        keyring_double = FakeKeyring()
        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=keyring_double,
            scrypt_n=2**10,
        )
        yield {
            "store": store,
            "clock": clock,
            "conn": conn,
            "data_dir": data_dir,
            "keyring": keyring_double,
            "tmp_path": tmp_path,
        }
    finally:
        conn.close()


def test_keyring_round_trip(store_fixture) -> None:
    store = store_fixture["store"]
    clock = store_fixture["clock"]
    conn = store_fixture["conn"]
    keyring_double = store_fixture["keyring"]
    data_dir = store_fixture["data_dir"]

    scopes = SCOPES + ["b-scope"]
    store.save("acct-1", TOKEN, scopes)

    res = store.load()
    assert res is not None
    assert isinstance(res, StoredToken)
    assert res.account == "acct-1"
    assert res.refresh_token == TOKEN
    assert res.scopes == ("b-scope", SCOPES[0])
    assert res.issued_at == clock.now()

    doc_str = keyring_double.get_password(SERVICE, KEYRING_USER)
    assert doc_str is not None
    assert TOKEN in doc_str

    row = conn.execute("SELECT * FROM oauth_token WHERE token_id = 1").fetchone()
    assert row is not None
    assert row["keyring_ref"] == "keyring"
    assert row["account_hash"] == hashlib.sha256(b"acct-1").hexdigest()
    assert row["scopes"] == f"b-scope {SCOPES[0]}"
    assert row["issued_at"] == "2026-01-15T12:00:00+00:00"
    assert row["expires_at"] == "2026-01-22T12:00:00+00:00"

    assert not (data_dir / FILE_NAME).exists()


def test_no_secret_in_database(store_fixture) -> None:
    store = store_fixture["store"]
    conn = store_fixture["conn"]

    store.save("acct-1", TOKEN, SCOPES)
    dump = "\n".join(conn.iterdump())

    assert TOKEN not in dump
    assert "acct-1" not in dump
    assert PASS not in dump


def test_delete(store_fixture) -> None:
    store = store_fixture["store"]
    keyring_double = store_fixture["keyring"]

    store.save("acct-1", TOKEN, SCOPES)
    assert keyring_double.store != {}

    store.delete()
    assert keyring_double.store == {}
    assert store.load() is None
    assert store.metadata() is None

    # Deleting on empty store does not raise
    store.delete()

    # Deleting on empty store with FailingKeyring does not raise
    store_fail = TokenStore(
        conn=store_fixture["conn"],
        data_dir=store_fixture["data_dir"],
        clock=store_fixture["clock"],
        keyring_module=FailingKeyring(),
        scrypt_n=2**10,
    )
    store_fail.delete()


def test_replace(store_fixture) -> None:
    store = store_fixture["store"]
    conn = store_fixture["conn"]

    store.save("acct-1", TOKEN, SCOPES)

    token2 = "rt-" + "y" * 5 + "-replacement"
    store.save("acct-2", token2, SCOPES)

    rows = conn.execute("SELECT COUNT(*) FROM oauth_token").fetchone()
    assert rows[0] == 1

    loaded = store.load()
    assert loaded is not None
    assert loaded.account == "acct-2"
    assert loaded.refresh_token == token2


def test_validation(store_fixture) -> None:
    store = store_fixture["store"]
    conn = store_fixture["conn"]
    clock = store_fixture["clock"]
    data_dir = store_fixture["data_dir"]

    # Invalid accounts
    with pytest.raises(ValueError):
        store.save("", TOKEN, SCOPES)
    with pytest.raises(ValueError):
        store.save(None, TOKEN, SCOPES)

    # Invalid tokens
    with pytest.raises(ValueError):
        store.save("acct", "", SCOPES)
    with pytest.raises(ValueError):
        store.save("acct", None, SCOPES)
    with pytest.raises(ValueError):
        store.save("acct", 5, SCOPES)

    # Invalid scopes
    with pytest.raises(ValueError):
        store.save("acct", TOKEN, [])
    with pytest.raises(ValueError):
        store.save("acct", TOKEN, ["a b"])
    with pytest.raises(ValueError):
        store.save("acct", TOKEN, [""])
    with pytest.raises(ValueError):
        store.save("acct", TOKEN, "abc")
    with pytest.raises(ValueError):
        store.save("acct", TOKEN, None)

    # Invalid scrypt_n
    with pytest.raises(ValueError):
        TokenStore(conn, data_dir, clock, scrypt_n=3)
    with pytest.raises(ValueError):
        TokenStore(conn, data_dir, clock, scrypt_n=2**9)
    with pytest.raises(ValueError):
        TokenStore(conn, data_dir, clock, scrypt_n=2**21)
    with pytest.raises(ValueError):
        TokenStore(conn, data_dir, clock, scrypt_n=True)
    with pytest.raises(ValueError):
        TokenStore(conn, data_dir, clock, scrypt_n=False)

    # Valid scrypt_n boundaries accepted
    s1 = TokenStore(conn, data_dir, clock, scrypt_n=2**10)
    assert s1 is not None
    s2 = TokenStore(conn, data_dir, clock, scrypt_n=2**20)
    assert s2 is not None

    # Nothing was stored
    count = conn.execute("SELECT COUNT(*) FROM oauth_token").fetchone()[0]
    assert count == 0


def test_file_fallback_round_trip(tmp_path: Path) -> None:
    conn = connect(tmp_path / "file.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )

        store.save("acct-1", TOKEN, SCOPES)

        token_file = data_dir / FILE_NAME
        assert token_file.exists()

        row = conn.execute("SELECT * FROM oauth_token WHERE token_id = 1").fetchone()
        assert row is not None
        assert row["keyring_ref"] == "file"

        res = store.load()
        assert res is not None
        assert res.account == "acct-1"
        assert res.refresh_token == TOKEN
        assert res.scopes == tuple(SCOPES)

        file_bytes = token_file.read_bytes()
        assert file_bytes.startswith(MAGIC)
        assert TOKEN.encode("utf-8") not in file_bytes
        assert b"acct-1" not in file_bytes
        assert PASS.encode("utf-8") not in file_bytes

        if os.name == "posix":
            file_mode = stat.S_IMODE(token_file.stat().st_mode)
            assert file_mode == 0o600

        dir_contents = [p.name for p in data_dir.iterdir()]
        assert dir_contents == [FILE_NAME]
    finally:
        conn.close()


def test_file_wrong_passphrase(tmp_path: Path) -> None:
    conn = connect(tmp_path / "wrong_pass.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        store.save("acct-1", TOKEN, SCOPES)

        store_wrong = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: "wrong-passphrase",
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        with pytest.raises(ReauthRequired) as exc_info:
            store_wrong.load()

        msg = str(exc_info.value)
        assert TOKEN not in msg
        assert PASS not in msg
        assert "wrong-passphrase" not in msg
    finally:
        conn.close()


def test_file_no_passphrase(tmp_path: Path) -> None:
    conn = connect(tmp_path / "no_pass.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store_none = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: None,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        with pytest.raises(AuthRequired) as exc1:
            store_none.save("acct-1", TOKEN, SCOPES)
        assert "YTMCP_TOKEN_PASSPHRASE" in str(exc1.value)

        assert not (data_dir / FILE_NAME).exists()
        assert conn.execute("SELECT COUNT(*) FROM oauth_token").fetchone()[0] == 0

        store_empty = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: "",
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        with pytest.raises(AuthRequired) as exc2:
            store_empty.save("acct-1", TOKEN, SCOPES)
        assert "YTMCP_TOKEN_PASSPHRASE" in str(exc2.value)

        # Save valid file, then load with None passphrase
        store_ok = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        store_ok.save("acct-1", TOKEN, SCOPES)

        with pytest.raises(AuthRequired) as exc3:
            store_none.load()
        assert "YTMCP_TOKEN_PASSPHRASE" in str(exc3.value)
    finally:
        conn.close()


def test_file_corrupt(tmp_path: Path) -> None:
    conn = connect(tmp_path / "corrupt.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        store.save("acct-1", TOKEN, SCOPES)
        token_file = data_dir / FILE_NAME

        corrupt_samples = [
            b"",
            b"garbage",
            MAGIC,
            MAGIC + bytes([5]) + 16 * b"\x00" + b"x",
            MAGIC + bytes([10]) + 16 * b"\x00" + b"not a fernet token",
        ]

        for sample in corrupt_samples:
            token_file.write_bytes(sample)
            with pytest.raises(ReauthRequired):
                store.load()

        token_file.unlink()
        with pytest.raises(ReauthRequired):
            store.load()
    finally:
        conn.close()


def test_header_exponent_is_used(tmp_path: Path) -> None:
    conn = connect(tmp_path / "exp.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store_small = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        store_small.save("acct-1", TOKEN, SCOPES)

        store_default = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=SCRYPT_N,
        )
        loaded = store_default.load()
        assert loaded is not None
        assert loaded.refresh_token == TOKEN
    finally:
        conn.close()


def test_keyring_set_failure_falls_back(tmp_path: Path) -> None:
    conn = connect(tmp_path / "set_fail.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=SetFailKeyring(),
            scrypt_n=2**10,
        )
        store.save("acct-1", TOKEN, SCOPES)

        row = conn.execute("SELECT keyring_ref FROM oauth_token WHERE token_id = 1").fetchone()
        assert row is not None
        assert row["keyring_ref"] == "file"
        assert (data_dir / FILE_NAME).exists()

        loaded = store.load()
        assert loaded is not None
        assert loaded.refresh_token == TOKEN
    finally:
        conn.close()


def test_keyring_load_failure(store_fixture) -> None:
    store = store_fixture["store"]
    conn = store_fixture["conn"]
    clock = store_fixture["clock"]
    data_dir = store_fixture["data_dir"]

    store.save("acct-1", TOKEN, SCOPES)

    fail_store = TokenStore(
        conn=conn,
        data_dir=data_dir,
        clock=clock,
        keyring_module=LoadFailKeyring(),
        scrypt_n=2**10,
    )
    with pytest.raises(ReauthRequired):
        fail_store.load()


def test_vanished_keyring_entry(store_fixture) -> None:
    store = store_fixture["store"]
    keyring_double = store_fixture["keyring"]
    conn = store_fixture["conn"]

    store.save("acct-1", TOKEN, SCOPES)
    keyring_double.store.clear()

    assert store.load() is None
    assert store.metadata() is None
    count = conn.execute("SELECT COUNT(*) FROM oauth_token").fetchone()[0]
    assert count == 0


def test_keyring_replaces_file(tmp_path: Path) -> None:
    conn = connect(tmp_path / "replace_file.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        file_store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        file_store.save("acct-1", TOKEN, SCOPES)
        assert (data_dir / FILE_NAME).exists()

        keyring_double = FakeKeyring()
        keyring_store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=keyring_double,
            scrypt_n=2**10,
        )
        keyring_store.save("acct-2", TOKEN, SCOPES)

        row = conn.execute("SELECT keyring_ref FROM oauth_token WHERE token_id = 1").fetchone()
        assert row is not None
        assert row["keyring_ref"] == "keyring"
        assert not (data_dir / FILE_NAME).exists()
    finally:
        conn.close()


def test_env_passphrase_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn = connect(tmp_path / "env.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        monkeypatch.setenv(PASSPHRASE_ENV, PASS)
        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        store.save("acct-1", TOKEN, SCOPES)
        loaded = store.load()
        assert loaded is not None
        assert loaded.refresh_token == TOKEN

        monkeypatch.delenv(PASSPHRASE_ENV, raising=False)
        with pytest.raises(AuthRequired) as exc:
            store.save("acct-1", TOKEN, SCOPES)
        assert PASSPHRASE_ENV in str(exc.value)
    finally:
        conn.close()


def test_salt_is_random(tmp_path: Path) -> None:
    conn = connect(tmp_path / "salt.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        store.save("acct-1", TOKEN, SCOPES)
        bytes1 = (data_dir / FILE_NAME).read_bytes()

        store.save("acct-1", TOKEN, SCOPES)
        bytes2 = (data_dir / FILE_NAME).read_bytes()

        assert bytes1 != bytes2
    finally:
        conn.close()


def test_repr_and_logs(store_fixture, caplog: pytest.LogCaptureFixture) -> None:
    store = store_fixture["store"]
    store.save("acct-1", TOKEN, SCOPES)
    loaded = store.load()
    assert loaded is not None

    rep = repr(loaded)
    st = str(loaded)
    assert TOKEN not in rep
    assert TOKEN not in st

    with caplog.at_level("DEBUG"):
        store.save("acct-1", TOKEN, SCOPES)
        store.load()
        store.delete()

    for r in caplog.records:
        msg = r.getMessage()
        assert TOKEN not in msg
        assert "acct-1" not in msg
        assert PASS not in msg


def test_metadata(store_fixture) -> None:
    store = store_fixture["store"]
    clock = store_fixture["clock"]

    assert store.metadata() is None

    store.save("acct-1", TOKEN, SCOPES)
    meta = store.metadata()
    assert meta is not None
    assert isinstance(meta, TokenMeta)
    assert meta.account_hash == hashlib.sha256(b"acct-1").hexdigest()
    assert meta.scopes == tuple(SCOPES)
    assert meta.keyring_ref == "keyring"
    assert meta.issued_at == clock.now()
    assert meta.expires_at == clock.now() + TOKEN_LIFETIME
    assert meta.expires_at - meta.issued_at == timedelta(days=7)


def test_default_scrypt_parameters(tmp_path: Path) -> None:
    assert SCRYPT_N == 2**15

    conn = connect(tmp_path / "default_cost.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
        )
        store.save("acct-1", TOKEN, SCOPES)
        loaded = store.load()
        assert loaded is not None
        assert loaded.refresh_token == TOKEN
    finally:
        conn.close()


def test_atomic_file_write_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn = connect(tmp_path / "atomic.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )

        def failing_replace(src: Path | str, dst: Path | str) -> None:
            raise OSError("Disk simulated full")

        monkeypatch.setattr(os, "replace", failing_replace)

        with pytest.raises(OSError, match="Disk simulated full"):
            store.save("acct-1", TOKEN, SCOPES)

        assert not (data_dir / FILE_NAME).exists()
        temp_files = [p for p in data_dir.iterdir() if p.name != FILE_NAME]
        assert temp_files == []
        assert conn.execute("SELECT COUNT(*) FROM oauth_token").fetchone()[0] == 0

        # Now test preservation of existing credential
        monkeypatch.undo()
        store.save("acct-1", TOKEN, SCOPES)
        original_bytes = (data_dir / FILE_NAME).read_bytes()

        monkeypatch.setattr(os, "replace", failing_replace)
        token2 = "rt-" + "z" * 5 + "-preserved"
        with pytest.raises(OSError, match="Disk simulated full"):
            store.save("acct-2", token2, SCOPES)

        assert (data_dir / FILE_NAME).read_bytes() == original_bytes
        temp_files_after = [p for p in data_dir.iterdir() if p.name != FILE_NAME]
        assert temp_files_after == []
        monkeypatch.undo()
        loaded = store.load()
        assert loaded is not None
        assert loaded.account == "acct-1"
    finally:
        conn.close()


def test_malformed_credential_document(store_fixture) -> None:
    store = store_fixture["store"]
    keyring_double = store_fixture["keyring"]

    valid_doc = {
        "account": "acct-1",
        "refresh_token": TOKEN,
        "scopes": SCOPES,
        "issued_at": datetime.now(UTC).isoformat(),
    }

    bad_payloads = [
        {},
        {**valid_doc, "account": ""},
        {**valid_doc, "account": 123},
        {**valid_doc, "refresh_token": ""},
        {**valid_doc, "refresh_token": None},
        {**valid_doc, "scopes": "bare-string"},
        {**valid_doc, "scopes": []},
        {**valid_doc, "scopes": ["a b"]},
        {**valid_doc, "scopes": [123]},
        {**valid_doc, "issued_at": ""},
        {**valid_doc, "issued_at": "not-a-datetime"},
        {**valid_doc, "issued_at": 12345},
    ]

    # Save once to create the database row
    store.save("acct-1", TOKEN, SCOPES)

    for bad in bad_payloads:
        keyring_double.set_password(SERVICE, KEYRING_USER, json.dumps(bad))
        with pytest.raises(ReauthRequired) as exc_info:
            store.load()
        msg = str(exc_info.value)
        assert TOKEN not in msg
        assert "acct-1" not in msg


class FailingConnection:
    """Connection wrapper simulating database write failures."""

    def __init__(self, real_conn: Any) -> None:
        self._conn = real_conn
        self.should_fail = False

    def execute(self, query: str, *args: Any) -> Any:
        if self.should_fail and query.startswith("INSERT OR REPLACE INTO oauth_token"):
            raise ConnectionError("Simulated database failure")
        return self._conn.execute(query, *args)

    def iterdump(self) -> Any:
        return self._conn.iterdump()

    def close(self) -> None:
        self._conn.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def test_database_write_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn = connect(tmp_path / "db_fail.db")
    fail_conn = FailingConnection(conn)
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"
        keyring_double = FakeKeyring()

        store = TokenStore(
            conn=fail_conn,  # type: ignore[arg-type]
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=keyring_double,
            scrypt_n=2**10,
        )

        fail_conn.should_fail = True

        # 1. First save with no previous credential
        with pytest.raises(ConnectionError, match="Simulated database failure"):
            store.save("acct-1", TOKEN, SCOPES)

        assert keyring_double.store == {}
        assert not (data_dir / FILE_NAME).exists()
        fail_conn.should_fail = False
        assert conn.execute("SELECT COUNT(*) FROM oauth_token").fetchone()[0] == 0

        # 2. Replacement save with existing credential: previous keyring restored
        store.save("acct-1", TOKEN, SCOPES)
        prev_doc = keyring_double.get_password(SERVICE, KEYRING_USER)

        fail_conn.should_fail = True
        token2 = "rt-" + "k" * 5 + "-replacement"
        with pytest.raises(ConnectionError, match="Simulated database failure"):
            store.save("acct-2", token2, SCOPES)

        assert keyring_double.get_password(SERVICE, KEYRING_USER) == prev_doc
        fail_conn.should_fail = False

        # 3. File fallback compensation: previous file restored
        file_store = TokenStore(
            conn=fail_conn,  # type: ignore[arg-type]
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FailingKeyring(),
            scrypt_n=2**10,
        )
        file_store.save("acct-1", TOKEN, SCOPES)
        prev_file_bytes = (data_dir / FILE_NAME).read_bytes()

        fail_conn.should_fail = True
        with pytest.raises(ConnectionError, match="Simulated database failure"):
            file_store.save("acct-2", token2, SCOPES)

        assert (data_dir / FILE_NAME).read_bytes() == prev_file_bytes
        fail_conn.should_fail = False

        # 4. Safe exception if restoration also fails
        def fail_restore(*args, **kwargs):
            raise RuntimeError("Restoration failed")

        monkeypatch.setattr(store, "_compensate_save_failure", fail_restore)
        fail_conn.should_fail = True
        with pytest.raises(RuntimeError) as exc_info:
            store.save("acct-3", token2, SCOPES)
        assert isinstance(exc_info.value.__cause__, ConnectionError)
        assert TOKEN not in str(exc_info.value)
    finally:
        conn.close()


def test_scope_normalization(store_fixture) -> None:
    store = store_fixture["store"]
    keyring_double = store_fixture["keyring"]

    store.save("acct-1", TOKEN, ["b", "a", "b", "c"])
    loaded = store.load()
    assert loaded is not None
    assert loaded.scopes == ("a", "b", "c")

    doc = json.loads(keyring_double.get_password(SERVICE, KEYRING_USER) or "{}")
    assert doc["scopes"] == ["a", "b", "c"]

    store.save("acct-1", TOKEN, ("z", "x", "y", "x"))
    loaded2 = store.load()
    assert loaded2 is not None
    assert loaded2.scopes == ("x", "y", "z")

    store.save("acct-1", TOKEN, {"gamma", "alpha", "beta"})
    loaded3 = store.load()
    assert loaded3 is not None
    assert loaded3.scopes == ("alpha", "beta", "gamma")


def test_metadata_does_not_access_credentials(tmp_path: Path) -> None:
    conn = connect(tmp_path / "meta.db")
    try:
        migrate(conn)
        clock = FakeClock(start=datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
        data_dir = tmp_path / "data"

        store_raising = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: (_ for _ in ()).throw(AssertionError("Passphrase called")),
            keyring_module=RaisingKeyring(),
            scrypt_n=2**10,
        )

        assert store_raising.metadata() is None

        # Save once using working store
        normal_store = TokenStore(
            conn=conn,
            data_dir=data_dir,
            clock=clock,
            passphrase_provider=lambda: PASS,
            keyring_module=FakeKeyring(),
            scrypt_n=2**10,
        )
        normal_store.save("acct-1", TOKEN, SCOPES)

        meta = store_raising.metadata()
        assert meta is not None
        assert meta.account_hash == hashlib.sha256(b"acct-1").hexdigest()
    finally:
        conn.close()
