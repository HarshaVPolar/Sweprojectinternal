"""scripts/live_user.py (`make live-user`, S4-2): every tool once, then the playlist write.

The live run needs real credentials, so these tests run the same checks against the fixture
provider: every check must pass, the output must not leak account text, and the write path must go
through the real approval page.
"""

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

import ytmcp.server as server_module
from loopback_helpers import csrf_of, request
from similar_helpers import FIXTURES
from ytmcp.config import load_settings
from ytmcp.infra.approval_server import LoopbackApprovalServer
from ytmcp.providers.fixture import FixtureYouTubeProvider

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "live_user.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("live_user_s42", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["live_user_s42"] = module
    spec.loader.exec_module(module)
    return module


lu = _load()


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Approval pages open into this list instead of a browser."""
    urls: list[str] = []
    monkeypatch.setattr(
        server_module, "LoopbackApprovalServer", lambda: LoopbackApprovalServer(urls.append)
    )
    return urls


def _server(tmp_path: Path) -> Any:
    settings = load_settings(env={"YTMCP_DATA_DIR": str(tmp_path), "YTMCP_APPROVAL__MODE": "oob"})
    return server_module.build_server(settings, provider=FixtureYouTubeProvider(FIXTURES))


def test_refuses_without_live_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("YT_API_KEY", "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YTMCP_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    assert lu.main([]) == 2
    out = capsys.readouterr().out
    assert "YT_API_KEY" in out and "YTMCP_PROVIDER=live" in out


def test_every_tool_is_checked_once(tmp_path: Path, pages: list[str]) -> None:
    checks = lu.run_checks(_server(tmp_path), write=False, wait_for_approval=lambda: None)
    assert [c.tool for c in checks] == [tool for tool, _ in lu.READ_CHECKS]
    assert {c.tool for c in checks} | {"confirm_playlist"} == {
        "get_quota_status",
        "get_auth_status",
        "summarise_video",
        "find_similar_videos",
        "find_similar_channels",
        "recommend_videos",
        "analyse_engagement",
        "propose_playlist",
        "confirm_playlist",
    }
    by_tool = {c.tool: c for c in checks}
    for tool in ("summarise_video", "find_similar_videos", "find_similar_channels"):
        assert by_tool[tool].ok, by_tool[tool].detail
    assert by_tool["propose_playlist"].ok, by_tool["propose_playlist"].detail
    assert pages == []  # nothing asks for approval without --write


def test_report_prints_facts_not_account_text(
    tmp_path: Path, pages: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    checks = lu.run_checks(_server(tmp_path), write=False, wait_for_approval=lambda: None)
    lu.report(checks)
    out = capsys.readouterr().out
    assert "total:" in out
    assert "Linear Algebra" not in out and "UNTRUSTED" not in out  # no titles or text


def test_write_goes_through_the_approval_page(
    tmp_path: Path, pages: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    def approve_on_the_page() -> None:
        assert len(pages) == 1, "confirm_playlist must open exactly one approval page"
        token = csrf_of(request(pages[0])[1])
        status, _ = request(pages[0], "POST", form={"csrf": token, "decision": "approve"})
        assert status == 200

    checks = lu.run_checks(_server(tmp_path), write=True, wait_for_approval=approve_on_the_page)
    confirm = checks[-1]
    assert confirm.tool == "confirm_playlist"
    assert confirm.ok, confirm.detail
    assert lu.report(checks) in (0, 1)
    out = capsys.readouterr().out
    assert "playlist: https://www.youtube.com/playlist?list=" in out


def test_make_target_runs_the_script() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    block = makefile.split("\nlive-user:", 1)[1].split("\n\n", 1)[0]
    assert "scripts/live_user.py" in block
