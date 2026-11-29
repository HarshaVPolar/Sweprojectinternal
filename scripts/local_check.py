"""Local health check script for YouTube Video Intelligence MCP server.

Builds the project, runs tests, starts the MCP server and calls one read-only
tool, and reports PASS, FAIL, or SKIP for each step. By default it uses the
fixture provider (no network, no quota). With --live it uses the live provider,
needs YT_API_KEY and calls summarise_video for one recorded video (1 unit).
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class StepResult:
    """Result of a single local-check step."""

    name: str
    passed: bool
    detail: str
    output_tail: str = ""
    skipped: bool = False


def tail(text: str, lines: int = 20) -> str:
    """Return the last requested number of lines from text."""
    if not text:
        return ""
    stripped = text.rstrip("\r\n")
    if not stripped:
        return ""
    all_lines = stripped.splitlines()
    if len(all_lines) <= lines:
        return "\n".join(all_lines)
    return "\n".join(all_lines[-lines:])


def run_command(
    name: str,
    args: Sequence[str],
    timeout: float | int,
    env: Mapping[str, str] | None = None,
) -> StepResult:
    """Run an external command and return a StepResult."""
    try:
        res = subprocess.run(
            list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            cwd=REPO_ROOT,
            env=env,
            timeout=timeout,
        )
        passed = res.returncode == 0
        detail = f"exit code {res.returncode}"
        output = res.stdout or ""
        return StepResult(name=name, passed=passed, detail=detail, output_tail=tail(output, 20))
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or exc.output or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        return StepResult(
            name=name,
            passed=False,
            detail=f"timed out after {timeout} s",
            output_tail=tail(output, 20),
        )
    except OSError as exc:
        target = args[0] if args else name
        return StepResult(
            name=name,
            passed=False,
            detail=f"failed to execute '{target}': {exc}",
            output_tail="",
        )


def format_step(result: StepResult) -> str:
    """Format a StepResult for console reporting."""
    if result.skipped:
        prefix = "[SKIP]"
    elif result.passed:
        prefix = "[PASS]"
    else:
        prefix = "[FAIL]"
    return f"{prefix} {result.name}: {result.detail}"


def step_build() -> StepResult:
    """Byte-compile files and verify package import."""
    cmd1 = [sys.executable, "-m", "compileall", "-q", "src", "scripts", "tests"]
    res1 = run_command("build", cmd1, timeout=60)
    if not res1.passed:
        return res1

    cmd2 = [sys.executable, "-c", "import ytmcp; print(ytmcp.__version__)"]
    res2 = run_command("build", cmd2, timeout=30)
    if not res2.passed:
        return res2

    version = (res2.output_tail or "").strip()
    detail = f"byte-compiled and imported package ({version})" if version else "ok"
    return StepResult(name="build", passed=True, detail=detail, output_tail="")


def step_tests() -> StepResult:
    """Run non-live test suite."""
    cmd = [sys.executable, "-m", "pytest", "-m", "not live", "-q"]
    return run_command("tests", cmd, timeout=900)


def _extract_payload(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structuredContent", None)
    if structured is None:
        structured = getattr(result, "structured_content", None)
    if structured is not None and isinstance(structured, dict):
        return cast(dict[str, Any], structured)
    content = getattr(result, "content", None)
    if isinstance(content, list):
        for item in content:
            text = getattr(item, "text", None)
            if isinstance(text, str):
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    continue
    return {}


FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "youtube"
Check = Callable[[Any], Awaitable[StepResult]]


def first_fixture_video_id() -> str:
    """Return the first video ID of the recorded fixtures (files in name order)."""
    for path in sorted(FIXTURE_DIR.glob("videos_list__*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("status", 200) >= 400:
            continue
        for item in (data.get("response") or {}).get("items", []):
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                return str(item["id"])
    raise RuntimeError("no recorded video found in tests/fixtures/youtube")


def _is_error(res: Any) -> bool:
    flag = getattr(res, "isError", None)
    return bool(flag if flag is not None else getattr(res, "is_error", False))


async def quota_check(session: Any) -> StepResult:
    """Default read-only call: get_quota_status (no quota, no network)."""
    res = await session.call_tool("get_quota_status", {})
    if _is_error(res):
        return StepResult(name="read-only call", passed=False, detail="call_tool returned error")
    payload = _extract_payload(res)
    if payload.get("ok") is not True:
        return StepResult(
            name="read-only call", passed=False, detail=f"payload ok was not true: {payload}"
        )
    return StepResult(
        name="read-only call", passed=True, detail="get_quota_status succeeded with ok=true"
    )


def summarise_check(video_id: str) -> Check:
    """Live read-only call: summarise_video for one recorded video (1 quota unit)."""

    async def check(session: Any) -> StepResult:
        res = await session.call_tool("summarise_video", {"video": video_id})
        payload = _extract_payload(res)
        if _is_error(res) or payload.get("ok") is not True:
            code = (payload.get("error") or {}).get("code", "error")
            return StepResult(
                name="read-only call",
                passed=False,
                detail=f"summarise_video {video_id} failed: {code}",
            )
        spent = (payload.get("quota") or {}).get("spent") or 0
        units = f"{spent}" if spent else "1 (planned)"
        return StepResult(
            name="read-only call",
            passed=True,
            detail=f"summarise_video {video_id} succeeded; units used: {units}",
        )

    return check


def _not_started(detail: str) -> list[StepResult]:
    return [
        StepResult(name="server start", passed=False, detail=detail),
        StepResult(
            name="read-only call", passed=False, detail="server did not start", skipped=True
        ),
    ]


async def _run_server_check(server_env: dict[str, str], check: Check) -> list[StepResult]:
    params = StdioServerParameters(command=sys.executable, args=["-m", "ytmcp"], env=server_env)
    try:
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tool_list = await session.list_tools()
                if "get_quota_status" not in [t.name for t in tool_list.tools]:
                    return _not_started("get_quota_status tool not found")
                start = StepResult(
                    name="server start", passed=True, detail="initialized and tools listed"
                )
                return [start, await check(session)]
    except Exception as exc:
        return _not_started(f"server error: {exc}")


def step_server(live: bool = False) -> list[StepResult]:
    """Start the MCP server (fixture provider, or live with --live) and make one call."""
    check = summarise_check(first_fixture_video_id()) if live else quota_check
    with tempfile.TemporaryDirectory() as tmp_dir:
        server_env = {
            **os.environ,
            "YTMCP_PROVIDER": "live" if live else "fixture",
            "YTMCP_DATA_DIR": tmp_dir,
        }
        try:
            return asyncio.run(asyncio.wait_for(_run_server_check(server_env, check), timeout=60))
        except TimeoutError:
            return _not_started("timed out after 60 s")


def _print_failed_tails(results: Sequence[StepResult]) -> None:
    for res in results:
        if not res.passed and res.output_tail:
            print(f"\n---- output tail (last 20 lines) of {res.name} ----")
            print(res.output_tail)


def _tally_results(results: Sequence[StepResult]) -> tuple[int, int, int]:
    failed = 0
    passed = 0
    total = 0
    for res in results:
        if res.skipped:
            if "server did not start" in res.detail:
                failed += 1
            elif res.name == "tests" and "skipped by --skip-tests" in res.detail:
                pass
            else:
                passed += 1
                total += 1
        elif res.passed:
            passed += 1
            total += 1
        else:
            failed += 1
    return passed, total, failed


def main(argv: list[str] | None = None) -> int:
    """Run local check suite."""
    args = list(sys.argv[1:] if argv is None else argv)
    live = "--live" in args
    if live and not os.environ.get("YT_API_KEY"):
        print(
            "--live needs the environment variable YT_API_KEY (a YouTube Data API key). "
            "Set it in your own terminal and run again."
        )
        return 2

    skip_tests = "--skip-tests" in args

    results: list[StepResult] = [step_build()]
    if skip_tests:
        results.append(
            StepResult(
                name="tests",
                passed=True,
                detail="skipped by --skip-tests",
                skipped=True,
            )
        )
    else:
        results.append(step_tests())

    results.extend(step_server(live=True) if live else step_server())

    for res in results:
        print(format_step(res))

    _print_failed_tails(results)

    passed, total, failed = _tally_results(results)
    if failed == 0:
        print(f"\nlocal-check: PASS ({passed}/{total} steps)")
        return 0

    print(f"\nlocal-check: FAIL ({failed} failed)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
