import re

from ytmcp.models import Candidate, Video

BEGINNER: tuple[str, ...] = (
    "intro",
    "introduction",
    "basics",
    "beginner",
    "overview",
    "101",
    "crash course",
)

ADVANCED: tuple[str, ...] = (
    "advanced",
    "deep dive",
    "proof",
    "theory",
    "masterclass",
    "graduate",
)


def _normalise_field(text: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    if not tokens:
        return " "
    return f" {' '.join(tokens)} "


def _matches_any_keyword(normalised_texts: list[str], keywords: tuple[str, ...]) -> bool:
    for norm in normalised_texts:
        for kw in keywords:
            if f" {kw} " in norm:
                return True
    return False


def _classify_level(v: Video) -> float:
    normalised_texts = [_normalise_field(v.title)]
    for tag in v.tags:
        normalised_texts.append(_normalise_field(tag))

    if _matches_any_keyword(normalised_texts, BEGINNER):
        return 0.0
    if _matches_any_keyword(normalised_texts, ADVANCED):
        return 1.0
    return 0.5


def difficulty(v: Video, max_item_s: int) -> float:
    if isinstance(max_item_s, bool) or not isinstance(max_item_s, int):
        raise TypeError("max_item_s must be an integer, not boolean or other type")
    if max_item_s < 1:
        raise ValueError("max_item_s must be greater than or equal to 1")

    level = _classify_level(v)

    if v.duration_s is None:
        duration_part = 0.0
    else:
        duration_part = min(1.0, v.duration_s / max_item_s)

    return 0.6 * duration_part + 0.4 * level


def order_playlist(items: list[Candidate]) -> list[Candidate]:
    return sorted(items, key=lambda c: (c.difficulty, -c.relevance, c.video_id))
