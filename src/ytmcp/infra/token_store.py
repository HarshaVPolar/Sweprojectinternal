"""Secure storage for OAuth refresh tokens using keyring and encrypted-file fallback."""

import base64
import collections.abc
import contextlib
import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import keyring
import keyring.errors
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from ytmcp.errors import AuthRequired, ReauthRequired
from ytmcp.infra.clock import Clock
from ytmcp.infra.db import transaction

SERVICE: str = "ytmcp"
KEYRING_USER: str = "default"
FILE_NAME: str = "token.enc"
MAGIC: bytes = b"YTMCPTOK1"
SCRYPT_N: int = 2**15
PASSPHRASE_ENV: str = "YTMCP_TOKEN_PASSPHRASE"
TOKEN_LIFETIME: timedelta = timedelta(days=7)


@dataclass(frozen=True)
class StoredToken:
    """Decrypted OAuth credential."""

    account: str
    refresh_token: str = field(repr=False)
    scopes: tuple[str, ...]
    issued_at: datetime

    def __str__(self) -> str:
        return (
            f"StoredToken(account={self.account!r}, "
            f"scopes={self.scopes!r}, issued_at={self.issued_at!r})"
        )


@dataclass(frozen=True)
class TokenMeta:
    """Non-sensitive metadata about stored credentials."""

    account_hash: str
    scopes: tuple[str, ...]
    keyring_ref: str
    issued_at: datetime
    expires_at: datetime


def _validate_string_field(val: Any, name: str) -> None:
    if not isinstance(val, str) or not val:
        raise ValueError(f"{name} must be a non-empty string")


def _validate_scopes(scopes: Any) -> tuple[str, ...]:
    if isinstance(scopes, (str, bytes)):
        raise ValueError("scopes cannot be a bare string")
    if not isinstance(scopes, (list, tuple, set)) or len(scopes) == 0:
        raise ValueError("scopes must be a non-empty list, tuple, or set")
    for s in scopes:
        if not isinstance(s, str) or not s:
            raise ValueError("Each scope must be a non-empty string")
        if any(c.isspace() for c in s):
            raise ValueError("Scope cannot contain whitespace")
    return tuple(sorted(set(scopes)))


def _validate_save_args(account: Any, refresh_token: Any, scopes: Any) -> tuple[str, ...]:
    _validate_string_field(account, "account")
    _validate_string_field(refresh_token, "refresh_token")
    return _validate_scopes(scopes)


def _write_file_atomic(data_dir: Path, content: bytes) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    target = data_dir / FILE_NAME
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=data_dir, delete=False) as tf:
            temp_path = Path(tf.name)
            if os.name == "posix":
                os.chmod(temp_path, 0o600)
            tf.write(content)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(temp_path, target)
        temp_path = None
    finally:
        if temp_path is not None and temp_path.exists():
            with contextlib.suppress(OSError):
                temp_path.unlink()


def _encrypt_payload(doc_json: str, passphrase: str, scrypt_n: int) -> bytes:
    exp = scrypt_n.bit_length() - 1
    salt = os.urandom(16)
    header = MAGIC + bytes([exp]) + salt

    kdf = Scrypt(
        salt=salt,
        length=32,
        n=scrypt_n,
        r=8,
        p=1,
    )
    derived_key = kdf.derive(passphrase.encode("utf-8"))
    fernet_key = base64.urlsafe_b64encode(derived_key)
    fernet = Fernet(fernet_key)
    encrypted_token = fernet.encrypt(doc_json.encode("utf-8"))
    return header + encrypted_token


def _decrypt_payload(content: bytes, passphrase: str) -> str:
    if len(content) <= 26 or not content.startswith(MAGIC):
        raise ReauthRequired("Invalid token file format")

    exp = content[9]
    if exp < 10 or exp > 20:
        raise ReauthRequired("Invalid scrypt exponent in token file")

    salt = content[10:26]
    fernet_token = content[26:]
    scrypt_n = 1 << exp

    try:
        kdf = Scrypt(
            salt=salt,
            length=32,
            n=scrypt_n,
            r=8,
            p=1,
        )
        derived_key = kdf.derive(passphrase.encode("utf-8"))
        fernet_key = base64.urlsafe_b64encode(derived_key)
        fernet = Fernet(fernet_key)
        decrypted_bytes = fernet.decrypt(fernet_token)
        return decrypted_bytes.decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError) as e:
        raise ReauthRequired("Failed to decrypt token file") from e


def _parse_json_dict(doc_str: str) -> dict[str, Any]:
    try:
        doc = json.loads(doc_str)
    except (json.JSONDecodeError, TypeError) as e:
        raise ReauthRequired("Invalid credential document format") from e
    if not isinstance(doc, dict):
        raise ReauthRequired("Credential document must be an object")
    return doc


def _validate_doc_scopes(scopes: Any) -> tuple[str, ...]:
    if not isinstance(scopes, list) or len(scopes) == 0:
        raise ReauthRequired("Invalid scopes in credential document")
    for s in scopes:
        if not isinstance(s, str) or not s or any(c.isspace() for c in s):
            raise ReauthRequired("Invalid scope item in credential document")
    return tuple(scopes)


def _validate_doc_issued_at(issued_at_str: Any) -> datetime:
    if not isinstance(issued_at_str, str) or not issued_at_str:
        raise ReauthRequired("Invalid issued_at in credential document")
    try:
        return datetime.fromisoformat(issued_at_str)
    except (ValueError, TypeError) as e:
        raise ReauthRequired("Invalid issued_at timestamp in credential document") from e


def _parse_and_validate_doc(doc_str: str) -> StoredToken:
    doc = _parse_json_dict(doc_str)
    account = doc.get("account")
    refresh_token = doc.get("refresh_token")
    if not isinstance(account, str) or not account:
        raise ReauthRequired("Invalid account in credential document")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise ReauthRequired("Invalid refresh_token in credential document")

    scopes_tuple = _validate_doc_scopes(doc.get("scopes"))
    issued_at = _validate_doc_issued_at(doc.get("issued_at"))

    return StoredToken(
        account=account,
        refresh_token=refresh_token,
        scopes=scopes_tuple,
        issued_at=issued_at,
    )


def _rollback_new_credential(new_ref: str, data_dir: Path, keyring_module: Any) -> None:
    if new_ref == "keyring":
        with contextlib.suppress(keyring.errors.KeyringError):
            keyring_module.delete_password(SERVICE, KEYRING_USER)
    elif new_ref == "file":
        (data_dir / FILE_NAME).unlink(missing_ok=True)


def _restore_previous_credential(
    prev_keyring_ref: str | None,
    prev_keyring_doc: str | None,
    prev_file_bytes: bytes | None,
    new_ref: str,
    data_dir: Path,
    keyring_module: Any,
) -> None:
    if prev_keyring_ref == "keyring":
        if prev_keyring_doc is not None:
            keyring_module.set_password(SERVICE, KEYRING_USER, prev_keyring_doc)
        if new_ref == "file":
            (data_dir / FILE_NAME).unlink(missing_ok=True)
    elif prev_keyring_ref == "file":
        if prev_file_bytes is not None:
            _write_file_atomic(data_dir, prev_file_bytes)
        if new_ref == "keyring":
            with contextlib.suppress(keyring.errors.KeyringError):
                keyring_module.delete_password(SERVICE, KEYRING_USER)


class TokenStore:
    """Manages secure storage of OAuth tokens across keyring and encrypted file."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        data_dir: str | Path,
        clock: Clock,
        passphrase_provider: collections.abc.Callable[[], str | None] | None = None,
        keyring_module: Any | None = None,
        scrypt_n: int = SCRYPT_N,
    ) -> None:
        if isinstance(scrypt_n, bool) or not isinstance(scrypt_n, int):
            raise ValueError("scrypt_n must be an integer power of two")
        if scrypt_n < 2**10 or scrypt_n > 2**20 or (scrypt_n & (scrypt_n - 1)) != 0:
            raise ValueError("scrypt_n must be a power of two between 2**10 and 2**20")

        self._conn = conn
        self._data_dir = Path(data_dir)
        self._clock = clock
        self._passphrase_provider = passphrase_provider
        self._keyring = keyring if keyring_module is None else keyring_module
        self._scrypt_n = scrypt_n

    def _get_passphrase(self) -> str:
        if self._passphrase_provider is not None:
            val = self._passphrase_provider()
        else:
            val = os.environ.get(PASSPHRASE_ENV)
        if not val:
            raise AuthRequired(
                f"Passphrase required; set the {PASSPHRASE_ENV} environment variable."
            )
        return val

    def _capture_previous_state(
        self,
    ) -> tuple[bool, str | None, str | None, bytes | None]:
        row = self._conn.execute(
            "SELECT keyring_ref FROM oauth_token WHERE token_id = 1"
        ).fetchone()
        if row is None:
            return (False, None, None, None)

        prev_ref = row["keyring_ref"]
        prev_doc: str | None = None
        prev_bytes: bytes | None = None

        if prev_ref == "keyring":
            with contextlib.suppress(Exception):
                prev_doc = self._keyring.get_password(SERVICE, KEYRING_USER)
        token_file = self._data_dir / FILE_NAME
        if token_file.exists():
            with contextlib.suppress(Exception):
                prev_bytes = token_file.read_bytes()

        return (True, prev_ref, prev_doc, prev_bytes)

    def _store_external_credential(self, doc_json: str) -> str:
        try:
            self._keyring.get_password(SERVICE, "__probe__")
            self._keyring.set_password(SERVICE, KEYRING_USER, doc_json)
            (self._data_dir / FILE_NAME).unlink(missing_ok=True)
            return "keyring"
        except keyring.errors.KeyringError:
            pass

        passphrase = self._get_passphrase()
        payload = _encrypt_payload(doc_json, passphrase, self._scrypt_n)
        _write_file_atomic(self._data_dir, payload)
        return "file"

    def _compensate_save_failure(
        self,
        had_prev: bool,
        prev_keyring_ref: str | None,
        prev_keyring_doc: str | None,
        prev_file_bytes: bytes | None,
        new_ref: str,
    ) -> None:
        if not had_prev:
            _rollback_new_credential(new_ref, self._data_dir, self._keyring)
        else:
            _restore_previous_credential(
                prev_keyring_ref,
                prev_keyring_doc,
                prev_file_bytes,
                new_ref,
                self._data_dir,
                self._keyring,
            )

    def save(
        self,
        account: str,
        refresh_token: str,
        scopes: list[str] | tuple[str, ...] | set[str],
    ) -> None:
        norm_scopes = _validate_save_args(account, refresh_token, scopes)
        issued_at = self._clock.now()
        expires_at = issued_at + TOKEN_LIFETIME

        doc_json = json.dumps(
            {
                "account": account,
                "refresh_token": refresh_token,
                "scopes": list(norm_scopes),
                "issued_at": issued_at.isoformat(),
            }
        )

        had_prev, prev_ref, prev_doc, prev_bytes = self._capture_previous_state()
        new_ref = self._store_external_credential(doc_json)

        account_hash = hashlib.sha256(account.encode("utf-8")).hexdigest()
        scopes_str = " ".join(norm_scopes)

        try:
            with transaction(self._conn):
                self._conn.execute(
                    "INSERT OR REPLACE INTO oauth_token "
                    "(token_id, account_hash, scopes, keyring_ref, issued_at, expires_at) "
                    "VALUES (1, ?, ?, ?, ?, ?)",
                    (
                        account_hash,
                        scopes_str,
                        new_ref,
                        issued_at.isoformat(),
                        expires_at.isoformat(),
                    ),
                )
        except Exception as db_exc:
            try:
                self._compensate_save_failure(had_prev, prev_ref, prev_doc, prev_bytes, new_ref)
            except Exception:
                raise RuntimeError(
                    "Database write failed and credential restoration failed"
                ) from db_exc
            raise

    def load(self) -> StoredToken | None:
        row = self._conn.execute(
            "SELECT keyring_ref FROM oauth_token WHERE token_id = 1"
        ).fetchone()
        if row is None:
            return None

        keyring_ref = row["keyring_ref"]
        if keyring_ref == "keyring":
            try:
                doc_str = self._keyring.get_password(SERVICE, KEYRING_USER)
            except keyring.errors.KeyringError as e:
                raise ReauthRequired("Keyring access failed") from e
            if doc_str is None:
                self._conn.execute("DELETE FROM oauth_token WHERE token_id = 1")
                return None
        elif keyring_ref == "file":
            token_file = self._data_dir / FILE_NAME
            if not token_file.exists():
                raise ReauthRequired("Token file does not exist")
            passphrase = self._get_passphrase()
            doc_str = _decrypt_payload(token_file.read_bytes(), passphrase)
        else:
            raise ReauthRequired("Unknown keyring_ref")

        return _parse_and_validate_doc(doc_str)

    def metadata(self) -> TokenMeta | None:
        row = self._conn.execute(
            "SELECT account_hash, scopes, keyring_ref, issued_at, expires_at "
            "FROM oauth_token WHERE token_id = 1"
        ).fetchone()
        if row is None:
            return None
        scopes_str = row["scopes"]
        scopes_tuple = tuple(scopes_str.split(" ")) if scopes_str else ()
        return TokenMeta(
            account_hash=row["account_hash"],
            scopes=scopes_tuple,
            keyring_ref=row["keyring_ref"],
            issued_at=datetime.fromisoformat(row["issued_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
        )

    def delete(self) -> None:
        try:
            self._keyring.delete_password(SERVICE, KEYRING_USER)
        except keyring.errors.KeyringError:
            pass

        try:
            token_file = self._data_dir / FILE_NAME
            token_file.unlink(missing_ok=True)
        except FileNotFoundError:
            pass

        self._conn.execute("DELETE FROM oauth_token WHERE token_id = 1")


__all__ = [
    "FILE_NAME",
    "KEYRING_USER",
    "MAGIC",
    "PASSPHRASE_ENV",
    "SCRYPT_N",
    "SERVICE",
    "TOKEN_LIFETIME",
    "StoredToken",
    "TokenMeta",
    "TokenStore",
]
