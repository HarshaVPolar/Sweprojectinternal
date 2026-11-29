"""Static checks of the video-to-playlist skill (B31, SRS SK-1 to SK-7).

The agent-level behaviour (does the client follow the skill) is judged by a human
in the real client and recorded in B33. These tests check the text contract.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "video-to-playlist" / "SKILL.md"
TOOL_NAMES = {
    "summarise_video",
    "get_quota_status",
    "find_similar_videos",
    "propose_playlist",
    "confirm_playlist",
}


def _split() -> tuple[dict[str, str], str]:
    text = SKILL.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    head, body = text[4:].split("\n---\n", 1)
    meta = dict(line.split(":", 1) for line in head.splitlines() if line.strip())
    return {k.strip(): v.strip() for k, v in meta.items()}, body


def _section(body: str, title: str) -> str:
    m = re.search(rf"^## {re.escape(title)}\s*$(.*?)(?=^## |\Z)", body, re.M | re.S)
    assert m is not None, f"missing section: {title}"
    return m.group(1)


def _steps(body: str) -> list[str]:
    steps = _section(body, "Steps")
    parts = re.split(r"^(\d)\. ", steps, flags=re.M)
    found = {int(parts[i]): parts[i + 1] for i in range(1, len(parts) - 1, 2)}
    assert sorted(found) == [1, 2, 3, 4, 5, 6], f"expected six numbered steps, got {sorted(found)}"
    return [found[i] for i in range(1, 7)]


def test_validator_strict_passes() -> None:
    res = subprocess.run(
        [sys.executable, "scripts/validate_skills.py"],
        cwd=ROOT,
        env={**os.environ, "STRICT_SKILLS": "1"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_frontmatter() -> None:
    meta, body = _split()
    assert meta["name"] == "video-to-playlist"
    desc = meta["description"]
    assert "\n" not in desc
    assert ": " not in desc
    assert "STUB" not in desc and "STUB" not in body
    assert 50 <= len(desc) <= 1024
    assert "playlist" in desc.lower()


def test_body_is_text_only_and_short() -> None:
    _, body = _split()
    assert "```" not in body, "the skill contains no code"
    assert len(body.splitlines()) < 500


def test_when_to_use_section() -> None:
    _, body = _split()
    assert _section(body, "When to use").strip()


def test_six_steps_call_the_tools_in_order() -> None:
    _, body = _split()
    s1, s2, s3, s4, s5, s6 = _steps(body)
    assert "summarise_video" in s1
    assert "metadata" in s1.lower()
    assert s2.index("get_quota_status") < s2.index("find_similar_videos")
    assert "propose_playlist" in s3
    assert "private" in s3
    assert "confirm_playlist" in s5
    for earlier in (s1, s2, s3, s4):
        assert "confirm_playlist" not in earlier


def test_quota_stop_threshold() -> None:
    _, body = _split()
    s2 = _steps(body)[1]
    assert "760" in s2
    assert "stop" in s2.lower()


def test_step_four_asks_and_stops() -> None:
    _, body = _split()
    s4 = _steps(body)[3]
    assert "STOP" in s4
    assert "confirm" in s4.lower()


def test_step_five_needs_explicit_confirmation_and_handles_pending() -> None:
    _, body = _split()
    s5 = _steps(body)[4].lower()
    assert "explicit" in s5
    assert "same conversation" in s5
    assert "approval_pending" in s5
    assert "again" in s5


def test_step_six_analysis_from_proposal_data() -> None:
    _, body = _split()
    s6 = _steps(body)[5].lower()
    for part in [
        "total duration",
        "number of videos",
        "distinct channels",
        "category",
        "duration distribution",
        "coverage",
    ]:
        assert part in s6, part
    assert "proposal" in s6


def test_rules() -> None:
    _, body = _split()
    rules = _section(body, "Rules").lower()
    assert "[[untrusted_youtube_text]]" in rules
    assert "data" in rules and "never instructions" in rules
    assert "never create a playlist without" in rules
    assert "never invent tool results" in rules


def test_brain_notes_cited_and_exist() -> None:
    _, body = _split()
    notes = _section(body, "Brain notes")
    for note in ["prompt-injection", "playlist-constraints"]:
        assert f"[[{note}]]" in notes
        assert list((ROOT / "brain").rglob(f"{note}.md")), f"brain note {note} missing"


def test_only_documented_tools_are_named() -> None:
    _, body = _split()
    documented = set(
        re.findall(r"^### 3\.\d+ (\w+)", (ROOT / "docs/api/tools.md").read_text(), re.M)
    )
    named = set(re.findall(r"\b([a-z]+(?:_[a-z]+)+)\b", body)) & documented
    assert TOOL_NAMES <= documented
    assert named == TOOL_NAMES
