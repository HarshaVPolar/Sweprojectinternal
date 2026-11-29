"""Live HTTP transport for YouTube Data API v3."""

import math
import random
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from ytmcp.config import Settings
from ytmcp.errors import AuthRequired, UpstreamError
from ytmcp.infra.oauth import READONLY, WRITE
from ytmcp.providers.api_provider import ApiBackedProvider
from ytmcp.providers.transport import (
    READ_METHODS,
    WRITE_METHODS,
    ApiHttpError,
    Params,
    error_reasons,
)

BASE_URL: str = "https://www.googleapis.com/youtube/v3"

PATHS: dict[str, str] = {
    "videos_list": "/videos",
    "search_list": "/search",
    "channels_list": "/channels",
    "subscriptions_list": "/subscriptions",
    "playlists_list": "/playlists",
    "playlist_items_list": "/playlistItems",
    "video_categories_list": "/videoCategories",
    "playlists_insert": "/playlists",
    "playlist_items_insert": "/playlistItems",
}


def _is_usable_key(key: Any) -> bool:
    """Return True if key is a non-empty string with non-whitespace characters."""
    return isinstance(key, str) and bool(key.strip())


def _is_usable_token(token: Any) -> bool:
    """Return True if token is a non-empty string with non-whitespace characters."""
    return isinstance(token, str) and bool(token.strip())


def _extract_access_token(creds_obj: Any) -> str:
    """Extract and validate access token from credentials object."""
    token = getattr(creds_obj, "access_token", None)
    if not _is_usable_token(token):
        raise AuthRequired("Authorisation is required.")
    return token


def _resolve_write_auth(
    credentials: Callable[[tuple[str, ...]], Any] | None,
) -> tuple[str | None, str | None]:
    """Resolve authentication for write operations."""
    if credentials is None:
        raise AuthRequired("Authorisation is required for write operations.")
    creds_obj = credentials((WRITE,))
    token = _extract_access_token(creds_obj)
    return None, f"Bearer {token}"


def _resolve_oauth_required_read(
    credentials: Callable[[tuple[str, ...]], Any] | None,
) -> tuple[str | None, str | None]:
    """Resolve authentication for read operations strictly requiring OAuth."""
    if credentials is None:
        raise AuthRequired("Authorisation is required for this request.")
    creds_obj = credentials((READONLY,))
    token = _extract_access_token(creds_obj)
    return None, f"Bearer {token}"


def _resolve_playlist_items_auth(
    credentials: Callable[[tuple[str, ...]], Any] | None,
    api_key: str | None,
) -> tuple[str | None, str | None]:
    """Resolve authentication for playlistItems.list with fallback."""
    if credentials is not None:
        try:
            creds_obj = credentials((READONLY,))
            token = _extract_access_token(creds_obj)
            return None, f"Bearer {token}"
        except AuthRequired:
            if _is_usable_key(api_key):
                return api_key, None
            raise

    if _is_usable_key(api_key):
        return api_key, None

    raise AuthRequired("Missing credentials. Set YT_API_KEY or authorise with OAuth.")


def _resolve_standard_read_auth(
    credentials: Callable[[tuple[str, ...]], Any] | None,
    api_key: str | None,
) -> tuple[str | None, str | None]:
    """Resolve authentication for standard read operations preferring API key."""
    if _is_usable_key(api_key):
        return api_key, None

    if credentials is not None:
        creds_obj = credentials((READONLY,))
        token = _extract_access_token(creds_obj)
        return None, f"Bearer {token}"

    raise AuthRequired("Missing credentials. Set YT_API_KEY or authorise with OAuth.")


def _convert_query_params(params: Params, api_key: str | None) -> dict[str, str]:
    """Convert scalar query parameters to string representation without mutating input."""
    query: dict[str, str] = {}
    for k, v in params.items():
        if isinstance(v, bool):
            query[k] = "true" if v else "false"
        elif isinstance(v, str):
            query[k] = v
        elif isinstance(v, int):
            query[k] = str(v)
        elif isinstance(v, float):
            if not math.isfinite(v):
                raise ValueError(f"Invalid float value for {k!r}: {v}")
            query[k] = str(v)
        else:
            raise ValueError(f"Unsupported parameter value type for {k!r}: {type(v).__name__}")
    if api_key is not None:
        query["key"] = api_key
    return query


def _validate_method(method: str, is_write: bool) -> str:
    """Validate method against allowed read/write methods and return URL path."""
    if is_write:
        if method not in WRITE_METHODS:
            raise ValueError(f"Invalid write method: {method!r}")
    else:
        if method not in READ_METHODS:
            raise ValueError(f"Invalid read method: {method!r}")
    path = PATHS.get(method)
    if path is None:
        raise ValueError(f"Unknown method: {method!r}")
    return path


def _parse_retry_after(response: httpx.Response) -> float | None:
    """Extract valid finite non-negative seconds from Retry-After header."""
    val_str = response.headers.get("Retry-After")
    if not val_str:
        return None
    try:
        val = float(val_str)
        if math.isfinite(val) and val >= 0.0:
            return min(val, 30.0)
    except (ValueError, TypeError):
        return None
    return None


def _is_retryable_response(response: httpx.Response) -> bool:
    """Check if HTTP response warrants retry (5xx, 429, or rate-limited 403)."""
    status = response.status_code
    if 500 <= status < 600:
        return True
    if status == 429:
        return True
    if status == 403:
        try:
            body = response.json()
        except Exception:
            return False
        reasons = error_reasons(body)
        return bool(reasons & {"rateLimitExceeded", "userRateLimitExceeded"})
    return False


def _compute_wait(attempt: int, response: httpx.Response | None, rng: Any) -> float:
    """Compute backoff wait time in seconds."""
    if response is not None and response.status_code in (429, 403):
        retry_after = _parse_retry_after(response)
        if retry_after is not None:
            return retry_after
    return 0.5 * (2**attempt) + rng.uniform(0.0, 0.25)


def _parse_response_body(response: httpx.Response) -> dict[str, Any]:
    """Parse and validate successful response body as JSON dictionary."""
    try:
        body = response.json()
    except Exception:
        raise UpstreamError("YouTube returned an unexpected response.") from None
    if not isinstance(body, dict):
        raise UpstreamError("YouTube returned an unexpected response.")
    return body


def _parse_error_body(response: httpx.Response) -> Any:
    """Extract dictionary from error response if valid JSON, otherwise empty dict."""
    try:
        body = response.json()
        if isinstance(body, dict):
            return body
    except Exception:
        pass
    return {}


class LiveTransport:
    """Live HTTP transport for raw YouTube Data API v3 calls over httpx."""

    def __init__(
        self,
        http_client: httpx.Client,
        settings: Settings,
        credentials: Callable[[tuple[str, ...]], Any] | None = None,
        api_key: str | None = None,
        quota_recorder: Callable[[str, int], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: Any = None,
    ) -> None:
        self._http_client = http_client
        self._settings = settings
        self._credentials = credentials
        self._api_key = api_key
        self._quota_recorder = quota_recorder
        self._sleep = sleep
        self._rng = rng if rng is not None else random.Random()

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        api_key: str | None = None,
        credentials: Callable[[tuple[str, ...]], Any] | None = None,
        quota_recorder: Callable[[str, int], None] | None = None,
        http_client: httpx.Client | None = None,
    ) -> "LiveTransport":
        """Build a transport with its own httpx client (per-request timeouts come from settings)."""
        return cls(
            http_client=http_client if http_client is not None else httpx.Client(),
            settings=settings,
            credentials=credentials,
            api_key=api_key,
            quota_recorder=quota_recorder,
        )

    def _resolve_auth(
        self,
        method: str,
        params: Params,
        is_write: bool,
    ) -> tuple[str | None, str | None]:
        """Determine authentication headers and parameters based on operation rules."""
        if is_write:
            return _resolve_write_auth(self._credentials)

        if "mine" in params or "myRating" in params or method == "subscriptions_list":
            return _resolve_oauth_required_read(self._credentials)

        if method == "playlist_items_list":
            return _resolve_playlist_items_auth(self._credentials, self._api_key)

        return _resolve_standard_read_auth(self._credentials, self._api_key)

    def _execute(
        self,
        method: str,
        path: str,
        http_method: str,
        params: Params,
        body: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """Execute HTTP request with retries, backoff and quota recording."""
        api_key, auth_header = self._resolve_auth(method, params, is_write=(http_method == "POST"))
        query_params = _convert_query_params(params, api_key)
        headers: dict[str, str] = {}
        if auth_header is not None:
            headers["Authorization"] = auth_header

        url = f"{BASE_URL}{path}"
        timeout = self._settings.limits.http_timeout_s
        retry_max = self._settings.limits.retry_max
        max_attempts = retry_max + 1

        for attempt in range(max_attempts):
            response: httpx.Response | None = None
            try:
                response = self._http_client.request(
                    http_method,
                    url,
                    params=query_params,
                    headers=headers,
                    json=body if http_method == "POST" else None,
                    timeout=timeout,
                )
            except httpx.TransportError:
                if attempt + 1 >= max_attempts:
                    raise UpstreamError("The request to YouTube failed after retries.") from None
                wait_time = _compute_wait(attempt, None, self._rng)
                self._sleep(wait_time)
                continue

            if response.is_success:
                parsed = _parse_response_body(response)
                if self._quota_recorder is not None:
                    cost = getattr(self._settings.quota.costs, method)
                    self._quota_recorder(method, cost)
                return parsed

            if _is_retryable_response(response):
                if attempt + 1 >= max_attempts:
                    err_body = _parse_error_body(response)
                    raise ApiHttpError(response.status_code, err_body)
                wait_time = _compute_wait(attempt, response, self._rng)
                self._sleep(wait_time)
                continue

            err_body = _parse_error_body(response)
            raise ApiHttpError(response.status_code, err_body)

        raise UpstreamError("The request to YouTube failed after retries.") from None

    def call(self, method: str, params: Params) -> dict[str, Any]:
        """Perform a read request and return decoded JSON body."""
        path = _validate_method(method, is_write=False)
        return self._execute(method, path, "GET", params, body=None)

    def post(
        self,
        method: str,
        params: Params,
        body: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Perform a write request with a body and return decoded JSON body."""
        path = _validate_method(method, is_write=True)
        return self._execute(method, path, "POST", params, body=body)


class LiveYouTubeProvider(ApiBackedProvider):
    """Concrete YouTube provider executing live API calls via LiveTransport."""

    def __init__(self, transport: LiveTransport) -> None:
        super().__init__(transport)

    @classmethod
    def create(
        cls,
        *,
        http_client: httpx.Client,
        settings: Settings,
        credentials: Callable[[tuple[str, ...]], Any] | None = None,
        api_key: str | None = None,
        quota_recorder: Callable[[str, int], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: Any = None,
    ) -> "LiveYouTubeProvider":
        transport = LiveTransport(
            http_client=http_client,
            settings=settings,
            credentials=credentials,
            api_key=api_key,
            quota_recorder=quota_recorder,
            sleep=sleep,
            rng=rng,
        )
        return cls(transport)


__all__ = [
    "BASE_URL",
    "LiveTransport",
    "LiveYouTubeProvider",
    "PATHS",
]
