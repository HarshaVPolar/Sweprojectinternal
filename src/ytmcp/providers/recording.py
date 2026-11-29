"""Recording transport and provider for capturing fixture files from API calls."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ytmcp.providers.api_provider import ApiBackedProvider
from ytmcp.providers.fixture import fixture_key
from ytmcp.providers.transport import ApiHttpError, ApiTransport, Params

FORBIDDEN_ARG_KEYS: frozenset[str] = frozenset(
    {
        "key",
        "access_token",
        "refresh_token",
        "client_secret",
    }
)


def _check_forbidden_args(params: Params) -> None:
    """Validate that parameters contain no sensitive credential keys."""
    for key in params:
        if key in FORBIDDEN_ARG_KEYS:
            raise ValueError(f"Forbidden parameter key: {key!r}")


def _write_recording(file_path: Path, data: dict[str, Any]) -> None:
    """Write recording file with deterministic sorted compact JSON."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        json.dumps(
            data,
            sort_keys=True,
            indent=1,
            ensure_ascii=True,
        )
        + "\n"
    )
    file_path.write_text(content, encoding="utf-8")


class RecordingTransport:
    """ApiTransport decorator recording requests and responses to fixture files."""

    def __init__(self, inner: ApiTransport, raw_dir: Path | str) -> None:
        self._inner = inner
        self._raw_dir = Path(raw_dir)

    def call(self, method: str, params: Params) -> dict[str, Any]:
        """Call inner transport and record response or ApiHttpError to disk."""
        _check_forbidden_args(params)

        key = fixture_key(method, dict(params))
        file_path = self._raw_dir / f"{key}.json"

        try:
            response = self._inner.call(method, params)
        except ApiHttpError as err:
            data = {
                "method": method,
                "args": dict(params),
                "status": err.status,
                "response": err.body,
            }
            _write_recording(file_path, data)
            raise

        data = {
            "method": method,
            "args": dict(params),
            "response": response,
        }
        _write_recording(file_path, data)
        return response

    def post(
        self,
        method: str,
        params: Params,
        body: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Post operations are unsupported during recording."""
        raise NotImplementedError("Recording is read-only.")


class RecordingProvider(ApiBackedProvider):
    """YouTubeProvider recording all API reads through RecordingTransport."""

    def __init__(self, inner: ApiTransport, raw_dir: Path | str) -> None:
        transport = RecordingTransport(inner, raw_dir)
        super().__init__(transport)


__all__ = [
    "FORBIDDEN_ARG_KEYS",
    "RecordingProvider",
    "RecordingTransport",
]
