"""Text sanitisation and boundary delimiter wrapping for untrusted YouTube metadata."""

import re
import unicodedata

OPEN_DELIMITER: str = "[[UNTRUSTED_YOUTUBE_TEXT]]"
CLOSE_DELIMITER: str = "[[/UNTRUSTED_YOUTUBE_TEXT]]"
MAX_SANITISE_PASSES: int = 10  # each pass can only shorten or reorder; two are enough in practice

DELIMITER_RE: re.Pattern[str] = re.compile(
    r"\[\[\s*/?\s*UNTRUSTED_YOUTUBE_TEXT\s*\]\]",
    re.I,
)

TAG_RE: re.Pattern[str] = re.compile(
    r"<(?:!--.*?--|[/!?]?[A-Za-z][^<>]*)>",
    re.S,
)


def _clean_control_chars(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text)
    spaced = norm.replace("\t", " ").replace("\n", " ").replace("\r", " ")
    return "".join(ch for ch in spaced if not unicodedata.category(ch).startswith("C"))


def _strip_delims_and_tags(text: str) -> str:
    stable = False
    for _ in range(100):
        new_text = DELIMITER_RE.sub("", text)
        new_text = TAG_RE.sub("", new_text)
        if new_text == text:
            stable = True
            break
        text = new_text

    if not stable:
        text = "".join(ch for ch in text if ch not in "<>[]")

    if re.search(r"<[^>]*<", text):
        text = text.replace("<", "").replace(">", "")

    return text


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    if max_len >= 4:
        return text[: max_len - 3].rstrip() + "..."
    return text[:max_len]


def sanitise_text(s: str, max_len: int = 500) -> str:
    """Sanitise untrusted text from YouTube metadata."""
    if not isinstance(s, str):
        raise TypeError("Input must be a string")
    if isinstance(max_len, bool) or not isinstance(max_len, int):
        raise TypeError("max_len must be an integer")
    if max_len < 1:
        raise ValueError("max_len must be at least 1")

    # Repeat until nothing changes: removing a control character, tag or delimiter can leave
    # combining marks adjacent and out of canonical order, which only the next NFKC fixes (#69).
    text = s
    for _ in range(MAX_SANITISE_PASSES):
        cleaned = _clean_control_chars(text)
        stripped = _strip_delims_and_tags(cleaned)
        collapsed = " ".join(stripped.split())
        if collapsed == text:
            break
        text = collapsed
    return _truncate(text, max_len)


def wrap_untrusted(s: str) -> str:
    """Wrap untrusted text between standard opening and closing delimiters."""
    if not isinstance(s, str):
        raise TypeError("Input must be a string")

    text = s
    stable = False
    for _ in range(100):
        new_text = DELIMITER_RE.sub("", text)
        if new_text == text:
            stable = True
            break
        text = new_text

    if not stable:
        text = text.replace("[", "").replace("]", "")

    return f"{OPEN_DELIMITER}\n{text}\n{CLOSE_DELIMITER}"
