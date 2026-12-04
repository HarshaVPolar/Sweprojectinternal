"""Live user check (S4-2, `make live-user`): every tool once against real YouTube, then optionally
one real playlist write behind the human approval page.

    python scripts/live_user.py           read-only tools and a playlist proposal (about 820 units)
    python scripts/live_user.py --write   also confirm the proposal: approve it on the page that
                                          opens, and a small private playlist is created

Needs YTMCP_PROVIDER=live, YT_API_KEY, YT_CLIENT_ID and YT_CLIENT_SECRET in this terminal, and a
Google test-user account with a YouTube channel. Prints only pass/fail facts: tool, OK or the error
code and next step, units spent, and the sizes of what came back. Never a key, a token, or titles,
names or IDs from the account; the one exception is the new playlist's own link with --write, so
you can open and delete it. Exit code 0 when every check passed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ytmcp.config import load_settings
from ytmcp.server import build_server

NEEDED = ("YT_API_KEY", "YT_CLIENT_ID", "YT_CLIENT_SECRET")
SEED_VIDEO = "E8YQPBHLUrY"  # a public linear algebra video, also in the recorded fixtures
SEED_CHANNEL = "@3blue1brown"
PROPOSAL = {
    "topic": "linear algebra",
    "total_duration": 900,
    "max_video_duration": 300,
    "language": "en",
    "title": "ytmcp live check (safe to delete)",
    "visibility": "private",
}
READ_CHECKS: list[tuple[str, dict[str, Any]]] = [
    ("get_quota_status", {}),
    ("get_auth_status", {}),
    ("summarise_video", {"video": SEED_VIDEO}),
    ("find_similar_videos", {"video": SEED_VIDEO, "limit": 5}),
    ("find_similar_channels", {"channel": SEED_CHANNEL, "limit": 5}),
    ("recommend_videos", {"limit": 5}),
    ("analyse_engagement", {}),
    ("propose_playlist", PROPOSAL),
]


@dataclass(frozen=True)
class Check:
    tool: str
    ok: bool
    spent: int
    detail: str
    data: dict[str, Any]


def payload(result: Any) -> dict[str, Any]:
    content = result.content if hasattr(result, "content") else result
    for block in content:
        try:
            data = json.loads(getattr(block, "text", ""))
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and "ok" in data:
            return data
    raise RuntimeError("tool result has no JSON envelope")


def sizes(data: Any) -> str:
    """Sizes of lists in the result, never their contents."""
    if not isinstance(data, dict):
        return ""
    parts = [f"{k}={len(v)}" for k, v in sorted(data.items()) if isinstance(v, list)]
    return ", ".join(parts)


def run_tool(server: Any, tool: str, args: dict[str, Any]) -> Check:
    env = payload(asyncio.run(server.call_tool(tool, args)))
    spent = int((env.get("quota") or {}).get("spent") or 0)
    data = env.get("data") or {}
    if env.get("ok"):
        return Check(tool, True, spent, sizes(data), data)
    err = env.get("error") or {}
    return Check(tool, False, spent, f"{err.get('code')}: {err.get('next_step')}", data)


def run_checks(server: Any, *, write: bool, wait_for_approval: Callable[[], None]) -> list[Check]:
    checks = [run_tool(server, tool, args) for tool, args in READ_CHECKS]
    proposal = checks[-1]
    if not write:
        return checks
    pid = proposal.data.get("proposal_id")
    if not proposal.ok or not pid:
        checks.append(Check("confirm_playlist", False, 0, "skipped: no proposal", {}))
        return checks
    first = run_tool(server, "confirm_playlist", {"proposal_id": pid})
    if not first.ok and first.detail.startswith("APPROVAL_PENDING"):
        wait_for_approval()
        first = run_tool(server, "confirm_playlist", {"proposal_id": pid})
    checks.append(first)
    return checks


def report(checks: list[Check]) -> int:
    for c in checks:
        mark = "PASS" if c.ok else "FAIL"
        extra = f" ({c.detail})" if c.detail else ""
        print(f"{mark} {c.tool}: {c.spent} units{extra}")
    created = next((c for c in checks if c.tool == "confirm_playlist" and c.ok), None)
    if created is not None:
        print(f"playlist: {created.data.get('playlist_url') or created.data.get('playlist_id')}")
        print("It is private. Delete it in YouTube when you have looked at it.")
    total = sum(c.spent for c in checks)
    print(f"total: {total} units; {sum(c.ok for c in checks)} of {len(checks)} passed")
    return 0 if all(c.ok for c in checks) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="also create the playlist")
    args = parser.parse_args(argv)

    missing = [name for name in NEEDED if not os.environ.get(name)]
    if os.environ.get("YTMCP_PROVIDER") != "live":
        missing.append("YTMCP_PROVIDER=live")
    if missing:
        print("Not set in this terminal:", ", ".join(missing))
        return 2

    server = build_server(load_settings())

    def wait_for_approval() -> None:
        input("Approve the playlist on the page that opened in your browser, then press Enter: ")

    return report(run_checks(server, write=args.write, wait_for_approval=wait_for_approval))


if __name__ == "__main__":
    sys.exit(main())
