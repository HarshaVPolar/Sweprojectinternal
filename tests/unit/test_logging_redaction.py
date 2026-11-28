"""Unit tests for JSON logging with secret redaction (B07)."""

import io
import json
import logging
import re
import sys
from collections.abc import Generator
from typing import Any

import pytest

from ytmcp.logging_setup import (
    RedactingFilter,
    bind_request,
    configure_logging,
    get_request_id,
    redact,
    set_outcome,
)

# Test samples built by string concatenation
AT = "ya29." + "A0ARrdaM-abc_DEF"
RT = "1//" + "0gAbCdEf-ghIJ"
KEY = "AI" + "za" + "a" * 35
BEARER = "Bearer " + "abcdefghijklmnopqrstuvwxyz0123"
ACCT = "1" * 21

REDACT_TEST_CASES = [
    ("mail a.b+c@example.com now", "mail redacted@example.invalid now"),
    ("token " + AT + " end", "token REDACTED end"),
    ("rt " + RT, "rt REDACTED"),
    ("key " + KEY, "key REDACTED"),
    ("h " + BEARER, "h REDACTED"),
    ("Authorization: " + BEARER, "Authorization: REDACTED"),
    ("id " + ACCT + " x", "id REDACTED x"),
    ("api_key=abcdef123", "api_key=REDACTED"),
    ('"client_secret": "s3cr3t"', '"client_secret": "REDACTED"'),
    ("a@b.org and c@d.org", "redacted@example.invalid and redacted@example.invalid"),
    (
        "channel UC" + "a" * 22 + " video dQw4w9WgXcQ",
        "channel UC" + "a" * 22 + " video dQw4w9WgXcQ",
    ),
    ("1" * 20, "1" * 20),
    ("1" * 22, "1" * 22),
    ("Bearer short", "Bearer short"),
    ("plain text", "plain text"),
    ("", ""),
]


@pytest.fixture(autouse=True)
def _restore_root_logger() -> Generator[None, None, None]:
    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level
    try:
        yield
    finally:
        for handler in list(root.handlers):
            if handler not in original_handlers:
                root.removeHandler(handler)
        root.handlers = original_handlers
        root.setLevel(original_level)


@pytest.mark.unit
@pytest.mark.parametrize("inp,expected", REDACT_TEST_CASES)
def test_redact_cases(inp: str, expected: str) -> None:
    assert redact(inp) == expected


@pytest.mark.unit
def test_redact_is_idempotent() -> None:
    for inp, _ in REDACT_TEST_CASES:
        once = redact(inp)
        twice = redact(once)
        assert twice == once


@pytest.mark.unit
def test_message_and_args() -> None:
    buf = io.StringIO()
    configure_logging(stream=buf)
    logger = logging.getLogger("t")
    logger.info("user %s token %s", "a@b.com", AT)

    lines = buf.getvalue().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["message"] == "user redacted@example.invalid token REDACTED"


@pytest.mark.unit
def test_extra_fields() -> None:
    buf = io.StringIO()
    configure_logging(stream=buf)
    logger = logging.getLogger("test_extra")

    extra: dict[str, Any] = {
        "access_token": "abc",
        "note": "mail a@b.com",
        "nested": {
            "refresh_token": "z",
            "items": [AT],
        },
        "n": 5,
    }
    logger.info("msg", extra=extra)

    lines = buf.getvalue().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])

    assert data["access_token"] == "REDACTED"
    assert data["note"] == "mail redacted@example.invalid"
    assert data["nested"]["refresh_token"] == "REDACTED"
    assert data["nested"]["items"] == ["REDACTED"]
    assert data["n"] == 5


@pytest.mark.unit
def test_exception_text() -> None:
    buf = io.StringIO()
    configure_logging(stream=buf)
    logger = logging.getLogger("test_exc")

    try:
        raise ValueError("bad " + AT)
    except ValueError:
        logger.exception("failed")

    line = buf.getvalue().strip()
    data = json.loads(line)

    assert data["message"] == "failed"
    assert "exception" in data
    assert "Traceback" in data["exception"]
    assert "REDACTED" in data["exception"]
    assert AT not in data["exception"]
    assert AT not in line
    assert ("bad " + AT) not in line


@pytest.mark.unit
def test_json_shape() -> None:
    buf = io.StringIO()
    configure_logging(stream=buf)
    logger = logging.getLogger("shape_logger")

    record_created_ts = 1700000000.123456
    record = logger.makeRecord(
        "shape_logger",
        logging.INFO,
        "test.py",
        1,
        "caf\u00e9 \u65e5\u672c",
        (),
        None,
    )
    record.created = record_created_ts
    logger.handle(record)

    lines = buf.getvalue().splitlines()
    assert len(lines) == 1
    raw_line = lines[0]
    data = json.loads(raw_line)

    top_keys = list(data.keys())
    assert top_keys[:4] == ["ts", "level", "logger", "message"]
    assert data["level"] == "INFO"
    assert data["logger"] == "shape_logger"
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$", data["ts"])
    assert data["ts"] == "2023-11-14T22:13:20.123456Z"
    assert data["message"] == "caf\u00e9 \u65e5\u672c"
    for k in ["request_id", "tool", "outcome", "units"]:
        assert k not in data


@pytest.mark.unit
def test_context() -> None:
    buf = io.StringIO()
    configure_logging(stream=buf)
    logger = logging.getLogger("ctx_logger")

    with bind_request("req-1", "find_similar_videos"):
        assert get_request_id() == "req-1"
        logger.info("first")
        record1 = json.loads(buf.getvalue().splitlines()[-1])
        assert record1["request_id"] == "req-1"
        assert record1["tool"] == "find_similar_videos"
        assert "outcome" not in record1

        set_outcome("ok", 3)
        logger.info("second")
        record2 = json.loads(buf.getvalue().splitlines()[-1])
        assert record2["outcome"] == "ok"
        assert record2["units"] == 3

        with bind_request("req-2", "x"):
            assert get_request_id() == "req-2"
            logger.info("nested")
            record_nested = json.loads(buf.getvalue().splitlines()[-1])
            assert record_nested["request_id"] == "req-2"
            assert record_nested["tool"] == "x"
            assert "outcome" not in record_nested
            assert "units" not in record_nested

        assert get_request_id() == "req-1"

    assert get_request_id() is None
    logger.info("after_outer")
    record_after = json.loads(buf.getvalue().splitlines()[-1])
    assert "request_id" not in record_after
    assert "tool" not in record_after

    with bind_request("req-3", "y"):
        logger.info("fresh")
        record_fresh = json.loads(buf.getvalue().splitlines()[-1])
        assert record_fresh["request_id"] == "req-3"
        assert "outcome" not in record_fresh
        assert "units" not in record_fresh


@pytest.mark.unit
def test_stderr_default(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()
    logger = logging.getLogger("stderr_logger")
    logger.info("msg to stderr")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err != ""
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["message"] == "msg to stderr"


@pytest.mark.unit
def test_idempotent_configure() -> None:
    buf = io.StringIO()
    configure_logging(stream=buf)
    configure_logging(stream=buf)

    root = logging.getLogger()
    json_handlers = [h for h in root.handlers if getattr(h, "name", None) == "ytmcp-json"]
    assert len(json_handlers) == 1

    logger = logging.getLogger("idem")
    logger.info("one")
    lines = buf.getvalue().splitlines()
    assert len(lines) == 1


@pytest.mark.unit
def test_levels() -> None:
    buf = io.StringIO()
    configure_logging("WARNING", stream=buf)
    logger = logging.getLogger("lvl")
    logger.info("dropped")
    logger.warning("kept")

    lines = buf.getvalue().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["message"] == "kept"

    configure_logging("debug", stream=buf)
    assert logging.getLogger().level == logging.DEBUG

    with pytest.raises(ValueError, match="LOUD"):
        configure_logging("LOUD", stream=buf)


@pytest.mark.unit
def test_filter_direct() -> None:
    flt = RedactingFilter()
    record = logging.LogRecord(
        name="direct",
        level=logging.INFO,
        pathname="direct.py",
        lineno=10,
        msg="user %s token %s",
        args=("a@b.com", AT),
        exc_info=None,
    )
    record.__dict__["access_token"] = "secret123"
    record.__dict__["custom_field"] = "phone and mail a@b.org"

    try:
        raise ValueError("exc " + AT)
    except ValueError:
        record.exc_info = sys.exc_info()

    ret = flt.filter(record)
    assert ret is True
    assert record.msg == "user redacted@example.invalid token REDACTED"
    assert record.args == ()
    assert record.__dict__["access_token"] == "REDACTED"
    assert record.__dict__["custom_field"] == "phone and mail redacted@example.invalid"
    assert record.exc_text is not None
    assert "REDACTED" in record.exc_text
    assert AT not in record.exc_text
