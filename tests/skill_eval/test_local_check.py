"""Final local-check tests (B32, SRS SK-9 to SK-12)."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "local_check.py"
SKILL = ROOT / "skills" / "local-check" / "SKILL.md"
FIXTURES = ROOT / "tests" / "fixtures" / "youtube"
DUMMY_KEY = "AIzaDUMMYKEYfortestsonly0000000000000"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("local_check_b32", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["local_check_b32"] = module
    spec.loader.exec_module(module)
    return module


lc = _load()


def _no_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lc, "step_build", lambda: lc.StepResult("build", True, "ok"))
    monkeypatch.setattr(lc, "step_tests", lambda: lc.StepResult("tests", True, "ok"))


def test_live_without_key_exits_2_and_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("YT_API_KEY", raising=False)

    def must_not_run() -> Any:
        raise AssertionError("no step may run without YT_API_KEY")

    monkeypatch.setattr(lc, "step_build", must_not_run)
    assert lc.main(["--live"]) == 2
    assert "YT_API_KEY" in capsys.readouterr().out


def test_first_fixture_video_id_is_recorded() -> None:
    vid = lc.first_fixture_video_id()
    assert len(vid) == 11
    recorded = set()
    for path in FIXTURES.glob("videos_list__*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        recorded |= {item["id"] for item in data["response"].get("items", [])}
    assert vid in recorded
    assert lc.first_fixture_video_id() == vid  # deterministic


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        self.calls.append((name, args))
        envelope = {
            "ok": True,
            "summary": "Summary based on metadata only.",
            "data": {"video_id": args["video"], "basis": "metadata"},
            "quota": {"spent": 1, "remaining": 9499, "estimate": None},
            "notices": [],
            "error": None,
        }
        return SimpleNamespace(
            isError=False,
            structuredContent=None,
            content=[
                SimpleNamespace(text=envelope["summary"]),
                SimpleNamespace(text=json.dumps(envelope)),
            ],
        )


def test_live_runs_summarise_and_prints_units(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("YT_API_KEY", DUMMY_KEY)
    _no_steps(monkeypatch)
    session = FakeSession()
    seen_env: dict[str, str] = {}

    async def fake_server_check(env: dict[str, str], check: Any) -> list[Any]:
        seen_env.update(env)
        start = lc.StepResult("server start", True, "initialized and tools listed")
        return [start, await check(session)]

    monkeypatch.setattr(lc, "_run_server_check", fake_server_check)
    assert lc.main(["--live"]) == 0
    out = capsys.readouterr().out

    assert seen_env["YTMCP_PROVIDER"] == "live"
    assert session.calls == [("summarise_video", {"video": lc.first_fixture_video_id()})]
    assert "summarise_video" in out
    assert "units used: 1" in out
    assert DUMMY_KEY not in out
    assert out.strip().endswith("local-check: PASS (4/4 steps)")


def test_live_failed_call_fails_the_step(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("YT_API_KEY", DUMMY_KEY)
    _no_steps(monkeypatch)

    class FailingSession(FakeSession):
        async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
            res = await super().call_tool(name, args)
            res.isError = True
            return res

    async def fake_server_check(env: dict[str, str], check: Any) -> list[Any]:
        return [lc.StepResult("server start", True, "ok"), await check(FailingSession())]

    monkeypatch.setattr(lc, "_run_server_check", fake_server_check)
    assert lc.main(["--live"]) == 1
    assert "[FAIL] read-only call" in capsys.readouterr().out


def test_default_mode_uses_fixtures_and_get_quota_status(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_steps(monkeypatch)
    session_calls: list[str] = []
    seen_env: dict[str, str] = {}

    class QuotaSession(FakeSession):
        async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
            session_calls.append(name)
            return await super().call_tool(name, {"video": "x"})

    async def fake_server_check(env: dict[str, str], check: Any) -> list[Any]:
        seen_env.update(env)
        return [lc.StepResult("server start", True, "ok"), await check(QuotaSession())]

    monkeypatch.setattr(lc, "_run_server_check", fake_server_check)
    assert lc.main([]) == 0
    assert seen_env["YTMCP_PROVIDER"] == "fixture"
    assert session_calls == ["get_quota_status"]


def test_default_run_needs_no_network() -> None:
    unreachable = "http://127.0.0.1:9"
    env = {k: v for k, v in os.environ.items() if k != "YT_API_KEY"}
    env.update(
        {
            "HTTP_PROXY": unreachable,
            "HTTPS_PROXY": unreachable,
            "ALL_PROXY": unreachable,
            "http_proxy": unreachable,
            "https_proxy": unreachable,
            "NO_PROXY": "",
        }
    )
    res = subprocess.run(
        [sys.executable, str(SCRIPT), "--skip-tests"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.strip().endswith("local-check: PASS (3/3 steps)")


def test_skill_is_final_and_documents_live() -> None:
    res = subprocess.run(
        [sys.executable, "scripts/validate_skills.py"],
        cwd=ROOT,
        env={**os.environ, "STRICT_SKILLS": "1"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stdout
    text = SKILL.read_text(encoding="utf-8")
    assert "STUB" not in text
    assert "rejected" not in text.lower()
    assert "--live" in text
    assert "YT_API_KEY" in text
    assert "summarise_video" in text
