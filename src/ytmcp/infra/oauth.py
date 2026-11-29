"""OAuth 2.0 PKCE authorization, token refresh and scope handling."""

import collections.abc
import contextlib
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import google.auth.exceptions
import google.auth.transport.requests
import google.oauth2.credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from ytmcp.errors import AuthRequired, ReauthRequired, UpstreamError

READONLY: str = "https://www.googleapis.com/auth/youtube.readonly"
WRITE: str = "https://www.googleapis.com/auth/youtube"
ALLOWED_SCOPES: frozenset[str] = frozenset({READONLY, WRITE})
AUTH_URI: str = "https://accounts.google.com/o/oauth2/auth"
TOKEN_URI: str = "https://oauth2.googleapis.com/token"
DEFAULT_ACCOUNT: str = "default"

GoogleRefreshError = google.auth.exceptions.RefreshError
GoogleTransportError = google.auth.exceptions.TransportError


@dataclass(frozen=True)
class Credentials:
    """OAuth access token and expiry details."""

    access_token: str = field(repr=False)
    expires_at: datetime
    scopes: tuple[str, ...]

    def __str__(self) -> str:
        return f"Credentials(expires_at={self.expires_at!r}, scopes={self.scopes!r})"


@dataclass(frozen=True)
class AuthResult:
    """Result of a completed user authorization flow."""

    refresh_token: str = field(repr=False)
    access_token: str = field(repr=False)
    expires_at: datetime
    scopes: tuple[str, ...]
    account: str

    def __str__(self) -> str:
        return (
            f"AuthResult(expires_at={self.expires_at!r}, "
            f"scopes={self.scopes!r}, account={self.account!r})"
        )


@dataclass(frozen=True)
class RefreshResult:
    """Result of an OAuth token refresh."""

    access_token: str = field(repr=False)
    expires_at: datetime

    def __str__(self) -> str:
        return f"RefreshResult(expires_at={self.expires_at!r})"


@dataclass(frozen=True)
class AuthStatus:
    """Public token presence and scope status."""

    has_token: bool
    scopes: tuple[str, ...]
    expires_at: datetime | None


class RefreshFailed(Exception):
    """Raised when an OAuth refresh is rejected (e.g. invalid_grant or HTTP 401)."""

    def __init__(self, message: str = "OAuth token refresh failed.") -> None:
        super().__init__(message)


Authoriser = collections.abc.Callable[[collections.abc.Sequence[str]], AuthResult]
Refresher = collections.abc.Callable[[str, collections.abc.Sequence[str]], RefreshResult]


def normalise_scopes(scopes: Any) -> tuple[str, ...]:
    """Validate and sort OAuth scopes."""
    if isinstance(scopes, (str, bytes)):
        raise ValueError("scopes cannot be a bare string")
    if not isinstance(scopes, collections.abc.Collection) or len(scopes) == 0:
        raise ValueError("scopes must be a non-empty collection")
    for s in scopes:
        if not isinstance(s, str):
            raise ValueError("All scope elements must be strings")
        if s not in ALLOWED_SCOPES:
            raise ValueError(f"Scope not allowed: {s!r}")
    return tuple(sorted(set(scopes)))


def satisfies(
    granted: collections.abc.Collection[str],
    requested: collections.abc.Collection[str],
) -> bool:
    """Check if granted scopes satisfy requested scopes, with WRITE satisfying READONLY."""
    granted_set = set(granted)
    for req in requested:
        if req in granted_set:
            continue
        if req == READONLY and WRITE in granted_set:
            continue
        return False
    return True


def to_utc(value: datetime | None) -> datetime:
    """Normalize datetime to timezone-aware UTC datetime."""
    if value is None or not isinstance(value, datetime):
        raise ValueError("Datetime value cannot be None")
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def read_client_credentials(
    env: collections.abc.Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Read OAuth client credentials from environment."""
    target_env = os.environ if env is None else env
    client_id = target_env.get("YT_CLIENT_ID")
    client_secret = target_env.get("YT_CLIENT_SECRET")

    if not client_id or not client_id.strip() or not client_secret or not client_secret.strip():
        raise AuthRequired(
            "Missing OAuth credentials. Set YT_CLIENT_ID and YT_CLIENT_SECRET for Desktop app."
        )
    return (client_id, client_secret)


def _make_flow(client_config: dict[str, Any], scopes: list[str], **kwargs: Any) -> Any:
    return InstalledAppFlow.from_client_config(client_config, scopes=scopes, **kwargs)


def _make_credentials(**kwargs: Any) -> Any:
    return google.oauth2.credentials.Credentials(**kwargs)


def _make_request() -> Any:
    return google.auth.transport.requests.Request()


def _has_status_401(exc: Exception) -> bool:
    if getattr(exc, "status_code", None) == 401 or getattr(exc, "status", None) == 401:
        return True
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", getattr(resp, "status", None)) == 401:
        return True
    if len(exc.args) > 1:
        data = exc.args[1]
        if isinstance(data, dict):
            code = data.get("status_code") or data.get("status") or data.get("code")
            return code == 401
        return data == 401
    return False


def _has_invalid_grant(exc: Exception) -> bool:
    if getattr(exc, "error", None) == "invalid_grant":
        return True
    if len(exc.args) > 1:
        data = exc.args[1]
        if isinstance(data, dict):
            return data.get("error") == "invalid_grant"
        return data == "invalid_grant"
    return False


def _is_refresh_failed(exc: Exception) -> bool:
    if not isinstance(exc, google.auth.exceptions.RefreshError):
        return False
    return _has_status_401(exc) or _has_invalid_grant(exc)


def _validate_returned_auth_creds(
    creds: Any, norm_scopes: tuple[str, ...]
) -> tuple[str, str, datetime, tuple[str, ...]]:
    token = getattr(creds, "token", None)
    refresh_token = getattr(creds, "refresh_token", None)
    if (
        not isinstance(token, str)
        or not token
        or not isinstance(refresh_token, str)
        or not refresh_token
    ):
        raise ReauthRequired("Google did not return a refresh token; authorise again")

    try:
        expiry_utc = to_utc(getattr(creds, "expiry", None))
    except (ValueError, TypeError) as exc:
        raise ReauthRequired("Invalid expiry timestamp in returned credentials") from exc

    reported_scopes = getattr(creds, "scopes", None)
    try:
        res_scopes = normalise_scopes(reported_scopes if reported_scopes else norm_scopes)
    except (ValueError, TypeError) as exc:
        raise ReauthRequired("Invalid scopes in returned credentials") from exc

    return (token, refresh_token, expiry_utc, res_scopes)


def build_default_authoriser(client_id: str, client_secret: str) -> Authoriser:
    """Build default local PKCE OAuth authoriser."""

    def authorise(scopes: collections.abc.Sequence[str]) -> AuthResult:
        norm_scopes = normalise_scopes(scopes)

        client_config = {
            "installed": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": AUTH_URI,
                "token_uri": TOKEN_URI,
                "redirect_uris": ["http://localhost"],
            }
        }

        scopes_str = ", ".join(norm_scopes)
        message = (
            f"ytmcp needs access to your YouTube account (scopes: {scopes_str}). "
            "Open this URL if your browser does not open: {url}"
        )

        try:
            flow = _make_flow(
                client_config,
                list(norm_scopes),
                autogenerate_code_verifier=True,
            )
            with contextlib.redirect_stdout(sys.stderr):
                creds = flow.run_local_server(
                    host="127.0.0.1",
                    port=0,
                    open_browser=True,
                    authorization_prompt_message=message,
                    success_message="ytmcp is authorised. You can close this window.",
                    access_type="offline",
                    prompt="consent",
                    include_granted_scopes="true",
                )
        except (AuthRequired, ReauthRequired, ValueError):
            raise
        except Exception as exc:
            raise AuthRequired(
                f"Authorisation was not completed ({exc.__class__.__name__})."
            ) from exc

        token, refresh_token, expiry_utc, res_scopes = _validate_returned_auth_creds(
            creds, norm_scopes
        )

        return AuthResult(
            refresh_token=refresh_token,
            access_token=token,
            expires_at=expiry_utc,
            scopes=res_scopes,
            account=DEFAULT_ACCOUNT,
        )

    return authorise


def build_default_refresher(client_id: str, client_secret: str) -> Refresher:
    """Build default OAuth token refresher."""

    def refresh(refresh_token: str, scopes: collections.abc.Sequence[str]) -> RefreshResult:
        norm_scopes = normalise_scopes(scopes)
        creds = _make_credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri=TOKEN_URI,
            client_id=client_id,
            client_secret=client_secret,
            scopes=list(norm_scopes),
        )
        req = _make_request()

        try:
            creds.refresh(req)
        except Exception as exc:
            if _is_refresh_failed(exc):
                raise RefreshFailed("OAuth token refresh failed.") from exc
            raise UpstreamError("Failed to refresh OAuth token upstream.") from exc

        token = getattr(creds, "token", None)
        expiry = getattr(creds, "expiry", None)
        if not isinstance(token, str) or not token:
            raise UpstreamError("Refreshed credential missing access token.")

        try:
            expiry_utc = to_utc(expiry)
        except (ValueError, TypeError) as exc:
            raise UpstreamError("Refreshed credential has invalid expiry.") from exc

        return RefreshResult(
            access_token=token,
            expires_at=expiry_utc,
        )

    return refresh


__all__ = [
    "ALLOWED_SCOPES",
    "AUTH_URI",
    "DEFAULT_ACCOUNT",
    "READONLY",
    "TOKEN_URI",
    "WRITE",
    "AuthResult",
    "AuthStatus",
    "Authoriser",
    "Credentials",
    "GoogleRefreshError",
    "GoogleTransportError",
    "RefreshFailed",
    "RefreshResult",
    "Refresher",
    "build_default_authoriser",
    "build_default_refresher",
    "normalise_scopes",
    "read_client_credentials",
    "satisfies",
    "to_utc",
]
