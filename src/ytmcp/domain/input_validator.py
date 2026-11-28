"""Input validation for video identifiers, channel references, and playlist requests."""

import collections.abc
import re
import unicodedata
import urllib.parse
from typing import Any, Literal

from pydantic import ValidationError

from ytmcp.errors import InvalidId, InvalidParameter
from ytmcp.models import ChannelRef, PlaylistRequest

MAX_INPUT_LEN: int = 2048

VIDEO_ID_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_ID_RE: re.Pattern[str] = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
HANDLE_RE: re.Pattern[str] = re.compile(r"^@[A-Za-z0-9._-]{3,30}$")
NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9._-]{1,100}$")

VIDEO_HOSTS: frozenset[str] = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
)
CHANNEL_HOSTS: frozenset[str] = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})

ALLOWED_PLAYLIST_KEYS: frozenset[str] = frozenset(
    {
        "topic",
        "total_duration",
        "max_video_duration",
        "language",
        "title",
        "visibility",
        "tolerance_pct",
    }
)
REQUIRED_PLAYLIST_KEYS: tuple[str, ...] = (
    "topic",
    "total_duration",
    "max_video_duration",
    "language",
)


def _check_raw_string(raw: str) -> None:
    if not isinstance(raw, str):
        raise InvalidId("Input must be a string")
    if not raw:
        raise InvalidId("Input must not be empty")
    if len(raw) > MAX_INPUT_LEN:
        raise InvalidId("Input exceeds maximum length")
    for ch in raw:
        if ch.isspace():
            raise InvalidId("Input must not contain whitespace")


def _check_netloc_and_host(parts: urllib.parse.SplitResult, allowed_hosts: frozenset[str]) -> None:
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise InvalidId("Scheme must be http or https")
    if "@" in parts.netloc:
        raise InvalidId("Userinfo is not permitted")
    if ":" in parts.netloc:
        raise InvalidId("Port is not permitted")
    hostname = parts.hostname.lower() if parts.hostname else ""
    if hostname not in allowed_hosts:
        raise InvalidId("Host is not allowed")


def _parse_and_validate_url(raw: str, allowed_hosts: frozenset[str]) -> urllib.parse.SplitResult:
    _check_raw_string(raw)
    url_str = raw if "://" in raw else f"https://{raw}"
    try:
        parts = urllib.parse.urlsplit(url_str)
    except ValueError as exc:
        raise InvalidId("Malformed URL") from exc
    _check_netloc_and_host(parts, allowed_hosts)
    return parts


def normalise_video_id(raw: str) -> str:
    """Return the canonical 11-character YouTube video ID."""
    if isinstance(raw, str) and VIDEO_ID_RE.fullmatch(raw):
        return raw

    parts = _parse_and_validate_url(raw, VIDEO_HOSTS)
    hostname = parts.hostname.lower() if parts.hostname else ""

    cand: str = ""
    if hostname == "youtu.be":
        segments = [seg for seg in parts.path.strip("/").split("/") if seg]
        if not segments:
            raise InvalidId("Missing video ID in youtu.be path")
        cand = segments[0]
    else:
        segments = [seg for seg in parts.path.strip("/").split("/") if seg]
        if parts.path == "/watch":
            query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
            v_list = query.get("v")
            if not v_list or not v_list[0]:
                raise InvalidId("Missing or empty 'v' parameter")
            cand = v_list[0]
        elif len(segments) >= 2 and segments[0] in ("shorts", "embed"):
            cand = segments[1]
        else:
            raise InvalidId("Unrecognized YouTube video URL path")

    if not VIDEO_ID_RE.fullmatch(cand):
        raise InvalidId(f"Invalid video ID format: {cand[:50]}")

    return cand


def _direct_channel_ref(raw: str) -> ChannelRef | None:
    if isinstance(raw, str):
        if CHANNEL_ID_RE.fullmatch(raw):
            return ChannelRef(kind="id", value=raw)
        if HANDLE_RE.fullmatch(raw):
            return ChannelRef(kind="handle", value=raw)
    return None


def _channel_ref_from_segments(segments: list[str]) -> ChannelRef:
    first = segments[0]
    if first == "channel":
        if len(segments) < 2 or not CHANNEL_ID_RE.fullmatch(segments[1]):
            raise InvalidId("Invalid channel ID")
        return ChannelRef(kind="id", value=segments[1])

    if first.startswith("@"):
        if not HANDLE_RE.fullmatch(first):
            raise InvalidId("Invalid handle format")
        return ChannelRef(kind="handle", value=first)

    if first in ("user", "c"):
        if len(segments) < 2 or not NAME_RE.fullmatch(segments[1]):
            raise InvalidId(f"Invalid {first} name")
        kind: Literal["username", "custom"] = "username" if first == "user" else "custom"
        return ChannelRef(kind=kind, value=segments[1])

    raise InvalidId("Unrecognized channel URL path")


def normalise_channel_ref(raw: str) -> ChannelRef:
    """Return a ChannelRef model with resolved kind and value."""
    direct = _direct_channel_ref(raw)
    if direct is not None:
        return direct

    parts = _parse_and_validate_url(raw, CHANNEL_HOSTS)
    segments = [seg for seg in parts.path.strip("/").split("/") if seg]
    if not segments:
        raise InvalidId("Missing channel path")

    return _channel_ref_from_segments(segments)


def _check_prohibited_unicode(text: str, param_name: str) -> None:
    for ch in text:
        if unicodedata.category(ch).startswith("C"):
            raise InvalidParameter(
                f"Parameter '{param_name}' is invalid: Prohibited control or format character"
            )


def _validate_types(raw: collections.abc.Mapping[str, object]) -> None:
    for key in ("total_duration", "max_video_duration"):
        val = raw[key]
        if isinstance(val, bool) or not isinstance(val, int):
            raise InvalidParameter(f"Parameter '{key}' is invalid: Must be an integer")

    if "tolerance_pct" in raw and raw["tolerance_pct"] is not None:
        tol = raw["tolerance_pct"]
        if isinstance(tol, bool) or not isinstance(tol, int):
            raise InvalidParameter("Parameter 'tolerance_pct' is invalid: Must be an integer")

    for key in ("topic", "language"):
        sval = raw[key]
        if not isinstance(sval, str):
            raise InvalidParameter(f"Parameter '{key}' is invalid: Must be a string")

    if "title" in raw and raw["title"] is not None and not isinstance(raw["title"], str):
        raise InvalidParameter("Parameter 'title' is invalid: Must be a string")

    if (
        "visibility" in raw
        and raw["visibility"] is not None
        and not isinstance(raw["visibility"], str)
    ):
        raise InvalidParameter("Parameter 'visibility' is invalid: Must be a string")


def _check_keys(raw: collections.abc.Mapping[str, object]) -> None:
    for key in raw:
        if key not in ALLOWED_PLAYLIST_KEYS:
            raise InvalidParameter(f"Parameter '{key}' is invalid: Unknown parameter")
    for key in REQUIRED_PLAYLIST_KEYS:
        if key not in raw:
            raise InvalidParameter(f"Parameter '{key}' is invalid: Required parameter is missing")


def _build_model_dict(
    raw: collections.abc.Mapping[str, object],
) -> dict[str, Any]:
    model_dict: dict[str, Any] = {
        "topic": raw["topic"],
        "total_duration_s": raw["total_duration"],
        "max_video_duration_s": raw["max_video_duration"],
        "language": raw["language"],
    }
    if "title" in raw and raw["title"] is not None:
        model_dict["title"] = raw["title"]
    if "visibility" in raw and raw["visibility"] is not None:
        model_dict["visibility"] = raw["visibility"]
    if "tolerance_pct" in raw and raw["tolerance_pct"] is not None:
        model_dict["tolerance_pct"] = raw["tolerance_pct"]
    return model_dict


def _map_pydantic_error(exc: ValidationError) -> InvalidParameter:
    first_error = exc.errors()[0]
    loc = first_error.get("loc", ())
    field_name = str(loc[0]) if loc else ""
    if field_name == "total_duration_s":
        param_name = "total_duration"
    elif field_name == "max_video_duration_s":
        param_name = "max_video_duration"
    elif field_name in (
        "topic",
        "language",
        "title",
        "visibility",
        "tolerance_pct",
    ):
        param_name = field_name
    else:
        param_name = "max_video_duration"
    reason = first_error.get("msg", "Invalid value")
    return InvalidParameter(f"Parameter '{param_name}' is invalid: {reason}")


def validate_playlist_request(
    raw: collections.abc.Mapping[str, object],
) -> PlaylistRequest:
    """Validate raw playlist parameters and return a PlaylistRequest model."""
    if not isinstance(raw, collections.abc.Mapping):
        raise InvalidParameter("Input must be a mapping")

    _check_keys(raw)
    _validate_types(raw)

    topic_val = raw["topic"]
    assert isinstance(topic_val, str)
    _check_prohibited_unicode(topic_val, "topic")

    if "title" in raw and raw["title"] is not None:
        title_val = raw["title"]
        assert isinstance(title_val, str)
        _check_prohibited_unicode(title_val, "title")

    model_dict = _build_model_dict(raw)
    try:
        return PlaylistRequest.model_validate(model_dict)
    except ValidationError as exc:
        raise _map_pydantic_error(exc) from exc
