"""JSON logging with secret redaction (B07).

Provides structured JSON logging to stderr with automatic secret redaction,
request context tracking, and custom field handling.
"""

import contextlib
import contextvars
import datetime
import json
import logging
import re
import sys
from collections.abc import Generator, Mapping
from typing import Any, TextIO

REDACTED: str = "REDACTED"
EMAIL_PLACEHOLDER: str = "redacted@example.invalid"
SECRET_KEYS: frozenset[str] = frozenset(
    {"access_token", "refresh_token", "client_secret", "authorization", "api_key"}
)

_RE_BEARER: re.Pattern[str] = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{20,}")
_RE_YA29: re.Pattern[str] = re.compile(r"ya29\.[A-Za-z0-9_-]+")
_RE_REFRESH: re.Pattern[str] = re.compile(r"1//0[A-Za-z0-9_-]+")
_RE_AIZA: re.Pattern[str] = re.compile(r"AIza[0-9A-Za-z_-]{35}")
_RE_EMAIL: re.Pattern[str] = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_RE_ACCOUNT_ID: re.Pattern[str] = re.compile(r"(?<!\d)\d{21}(?!\d)")
_RE_KEY_VALUE: re.Pattern[str] = re.compile(
    r"(?i)\b(access_token|refresh_token|client_secret|authorization|api_key)\b"
    r"([\"']?\s*[:=]\s*[\"']?)([^\s\"',;&]+)"
)

_var_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ytmcp_request_id", default=None
)
_var_tool: contextvars.ContextVar[str | None] = contextvars.ContextVar("ytmcp_tool", default=None)
_var_outcome: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ytmcp_outcome", default=None
)
_var_units: contextvars.ContextVar[int | None] = contextvars.ContextVar("ytmcp_units", default=None)

RESERVED_KEYS: frozenset[str] = frozenset(
    {
        "ts",
        "level",
        "logger",
        "message",
        "request_id",
        "tool",
        "outcome",
        "units",
        "exception",
    }
)


def redact(text: str) -> str:
    """Redact sensitive patterns from text in strict priority order."""
    text = _RE_BEARER.sub(REDACTED, text)
    text = _RE_YA29.sub(REDACTED, text)
    text = _RE_REFRESH.sub(REDACTED, text)
    text = _RE_AIZA.sub(REDACTED, text)
    text = _RE_EMAIL.sub(EMAIL_PLACEHOLDER, text)
    text = _RE_ACCOUNT_ID.sub(REDACTED, text)
    return _RE_KEY_VALUE.sub(r"\g<1>\g<2>" + REDACTED, text)


def redact_value(value: Any, key: Any = None) -> Any:
    """Recursively redact sensitive mapping keys and pattern-bearing strings."""
    if isinstance(key, str) and key.lower() in SECRET_KEYS:
        return REDACTED
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Mapping):
        return {k: redact_value(v, key=k) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(redact_value(v) for v in value)
    if isinstance(value, list):
        return [redact_value(v) for v in value]
    return value


class RedactingFilter(logging.Filter):
    """Filter that sanitises message, extra fields, and exceptions."""

    _STANDARD_ATTRS: frozenset[str] = frozenset(
        {
            "args",
            "asctime",
            "created",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "module",
            "msecs",
            "message",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "taskName",
        }
    )

    def filter(self, record: logging.LogRecord) -> bool:
        """Sanitise record message, arguments, extra fields, and exception text."""
        record.msg = redact(record.getMessage())
        record.args = ()
        for attr, val in list(record.__dict__.items()):
            if attr not in self._STANDARD_ATTRS and not attr.startswith("_"):
                record.__dict__[attr] = redact_value(val, key=attr)
        if record.exc_info:
            formatted = logging.Formatter().formatException(record.exc_info)
            record.exc_text = redact(formatted)
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


class JsonFormatter(logging.Formatter):
    """Formatter that outputs single-line JSON with reserved key ordering."""

    def format(self, record: logging.LogRecord) -> str:
        """Format a LogRecord into a single JSON line."""
        dt = datetime.datetime.fromtimestamp(record.created, tz=datetime.UTC)
        if dt.microsecond:
            ts = f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}.{dt.microsecond:06d}Z"
        else:
            ts = f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}Z"

        msg_str = record.msg if isinstance(record.msg, str) else str(record.msg)
        payload: dict[str, Any] = {
            "ts": ts,
            "level": record.levelname,
            "logger": record.name,
            "message": msg_str,
        }

        req_id = _var_request_id.get()
        if req_id is not None:
            payload["request_id"] = req_id
        tool_val = _var_tool.get()
        if tool_val is not None:
            payload["tool"] = tool_val
        outcome_val = _var_outcome.get()
        if outcome_val is not None:
            payload["outcome"] = outcome_val
        units_val = _var_units.get()
        if units_val is not None:
            payload["units"] = units_val

        for attr, val in record.__dict__.items():
            if attr not in RedactingFilter._STANDARD_ATTRS and not attr.startswith("_"):
                if attr not in RESERVED_KEYS:
                    payload[attr] = val

        if record.exc_text:
            payload["exception"] = record.exc_text

        return json.dumps(payload, ensure_ascii=False, default=lambda obj: redact(str(obj)))


@contextlib.contextmanager
def bind_request(request_id: str, tool: str) -> Generator[None, None, None]:
    """Context manager to bind request_id and tool name, resetting outcome and units."""
    t_req = _var_request_id.set(request_id)
    t_tool = _var_tool.set(tool)
    t_outcome = _var_outcome.set(None)
    t_units = _var_units.set(None)
    try:
        yield
    finally:
        _var_request_id.reset(t_req)
        _var_tool.reset(t_tool)
        _var_outcome.reset(t_outcome)
        _var_units.reset(t_units)


def set_outcome(outcome: str, units: int) -> None:
    """Set the outcome status and units consumed for the current request."""
    _var_outcome.set(outcome)
    _var_units.set(units)


def get_request_id() -> str | None:
    """Return the current active request ID if inside a request context."""
    return _var_request_id.get()


def configure_logging(level: str = "INFO", stream: TextIO | None = None) -> None:
    """Configure root logger with JSON stream handler and secret redactor."""
    levels: dict[str, int] = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
        "CRITICAL": logging.CRITICAL,
    }
    lvl = level.upper()
    if lvl not in levels:
        raise ValueError(f"Invalid log level: {level}")

    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "name", None) == "ytmcp-json":
            root.removeHandler(handler)

    out_stream = stream if stream is not None else sys.stderr
    handler = logging.StreamHandler(out_stream)
    handler.set_name("ytmcp-json")
    handler.addFilter(RedactingFilter())
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(levels[lvl])
