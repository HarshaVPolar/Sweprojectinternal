"""Fuzz testing for sanitiser and untrusted wrapper."""

import re
import unicodedata

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ytmcp.domain.sanitiser import sanitise_text, wrap_untrusted

pytestmark = pytest.mark.security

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


@settings(max_examples=300, deadline=None)
@given(s=st.text())
def test_fuzz_sanitiser(s: str) -> None:
    out = sanitise_text(s)

    assert not any(unicodedata.category(c).startswith("C") for c in out)
    assert TAG_RE.search(out) is None
    assert DELIM_RE.search(out) is None
    assert len(out) <= 500

    wrapped = wrap_untrusted(out)
    lines = wrapped.splitlines()
    assert lines.count(OPEN) == 1
    assert lines.count(CLOSE) == 1

    assert sanitise_text(out) == out
