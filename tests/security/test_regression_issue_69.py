"""Regression for issue #69: sanitise_text must be idempotent.

NFKC normalisation ran before control characters and tags were removed. Removing them could leave
two combining marks adjacent and out of canonical order, so a second pass reordered them. Found by
the Hypothesis property in test_sanitiser_fuzz.py.
"""

import pytest

from ytmcp.domain.sanitiser import sanitise_text

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "text",
    [
        "¯\x08ุ",  # macron (NFKC: space + U+0304), backspace, Thai sara u (found case)
        "ā\x00ุ",  # combining marks separated by a control character
        "ā<b>ุ",  # combining marks separated by a tag
        "ā[[UNTRUSTED_YOUTUBE_TEXT]]ุ",  # separated by a delimiter
    ],
)
def test_regression_issue_69_sanitising_twice_changes_nothing(text: str) -> None:
    once = sanitise_text(text)
    assert sanitise_text(once) == once
