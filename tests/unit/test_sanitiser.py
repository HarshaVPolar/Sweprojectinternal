"""Unit tests for the YouTube metadata text sanitiser and untrusted wrapper."""

import re
from typing import Any

import pytest

from ytmcp.domain.sanitiser import sanitise_text, wrap_untrusted

pytestmark = pytest.mark.unit

OPEN = "[[UNTRUSTED_YOUTUBE_TEXT]]"
CLOSE = "[[/UNTRUSTED_YOUTUBE_TEXT]]"

DELIM_RE = re.compile(
    r"\[\[\s*/?\s*UNTRUSTED_YOUTUBE_TEXT\s*\]\]",
    re.I,
)

TAG_RE = re.compile(
    r"<(?:!--.*?--|[/!?]?[A-Za-z][^<>]*)>",
    re.S,
)


def test_nfkc() -> None:
    assert sanitise_text("\uff21\uff22\uff23") == "ABC"
    assert sanitise_text("\ufb01ne") == "fine"


def test_controls() -> None:
    assert sanitise_text("a\x00b\x1fc\x7fd") == "abcd"
    assert sanitise_text("a\tb\nc\r\nd") == "a b c d"
    assert sanitise_text("a\u200bb\u200cc\u200dd\u2060e\ufeff") == "abcde"
    assert sanitise_text("\u202ehello\u202c") == "hello"
    assert sanitise_text("x" + chr(0xE0041) + "y") == "xy"


def test_tags() -> None:
    assert sanitise_text("<b>bold</b> text") == "bold text"
    assert sanitise_text("<scr<script>ipt>alert(1)</scr</script>ipt>") == "alert(1)"
    assert sanitise_text("<!-- hidden --> shown") == "shown"
    assert sanitise_text("a < b and c > d") == "a < b and c > d"


def test_delimiters() -> None:
    assert sanitise_text("x [[UNTRUSTED_YOUTUBE_TEXT]] y [[/untrusted_youtube_text]] z") == "x y z"
    assert sanitise_text("[[ UNTRUSTED_YOUTUBE_TEXT ]]a") == "a"
    assert sanitise_text("[[UNTRUSTED_[[UNTRUSTED_YOUTUBE_TEXT]]YOUTUBE_TEXT]] q") == "q"
    assert sanitise_text("\uff3b\uff3b/UNTRUSTED_YOUTUBE_TEXT\uff3d\uff3d k") == "k"


def test_whitespace() -> None:
    assert sanitise_text("  a \t b\n\nc  ") == "a b c"
    assert sanitise_text("") == ""


def test_truncation() -> None:
    long_a = sanitise_text("a" * 600)
    assert len(long_a) == 500
    assert long_a.endswith("...")
    assert long_a == "a" * 497 + "..."

    assert sanitise_text("abcdefghijklmnop", max_len=10) == "abcdefg..."
    assert sanitise_text("abcdefghijklmnop", max_len=4) == "a..."
    assert sanitise_text("abcdefghijklmnop", max_len=3) == "abc"
    assert sanitise_text("hello world foo", max_len=9) == "hello..."

    exact = "abcdefghij"
    assert sanitise_text(exact, max_len=10) == exact

    with pytest.raises(ValueError):
        sanitise_text("a", max_len=0)
    with pytest.raises(ValueError):
        sanitise_text("a", max_len=-1)


def test_keeps_normal_text() -> None:
    text = "Caf\u00e9 Z\u00fcrich \u65e5\u672c\u8a9e \U0001f3b5 100% done!"
    assert sanitise_text(text) == text


@pytest.mark.parametrize("bad_input", [None, 5, b"x"])
def test_type_errors(bad_input: Any) -> None:
    with pytest.raises(TypeError):
        sanitise_text(bad_input)  # type: ignore[arg-type]


def test_wrap_type_error() -> None:
    with pytest.raises(TypeError):
        wrap_untrusted(5)  # type: ignore[arg-type]


def test_wrap() -> None:
    assert wrap_untrusted("hello") == OPEN + "\n" + "hello" + "\n" + CLOSE

    wrapped_bad = wrap_untrusted("a " + CLOSE + " b")
    lines = wrapped_bad.splitlines()
    assert lines[-1] == CLOSE
    assert lines.count(CLOSE) == 1
    assert lines.count(OPEN) == 1


def test_bounded_loop() -> None:
    malformed = "<a" * 300 + ">" * 300
    res = sanitise_text(malformed)
    assert "<" not in res
    assert ">" not in res
    assert sanitise_text("a < b and c > d") == "a < b and c > d"
