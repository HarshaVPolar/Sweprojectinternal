"""Unit tests for ytmcp.server."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ytmcp.__main__ import main
from ytmcp.config import ConfigError, load_settings
from ytmcp.errors import AuthRequired
from ytmcp.infra.clock import FakeClock
from ytmcp.providers.base import YouTubeProvider
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.providers.live import LiveTransport, LiveYouTubeProvider
from ytmcp.providers.recording import RecordingProvider
from ytmcp.server import (
    DEFAULT_FIXTURE_DIR,
    TOOL_REGISTRARS,
    build_runtime,
    build_server,
    create_provider,
    stub_quota_status,
)


def _get_hint(ann: object, camel: str, snake: str) -> object:
    val = getattr(ann, camel, None)
    return val if val is not None else getattr(ann, snake, None)


@pytest.mark.unit
def test_stub_status_defaults() -> None:
    settings = load_settings(env={})
    clock = FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC), reset_tz=settings.quota.reset_tz)
    status = stub_quota_status(settings, clock)

    assert status.used_today == 0
    assert status.remaining == 9500
    assert status.reserve == 500
    assert status.machine_remaining == 2000
    assert status.reset_at == datetime(2026, 1, 16, 8, 0, tzinfo=UTC)
    assert status.exhausted is False


@pytest.mark.unit
def test_stub_status_custom() -> None:
    env = {
        "YTMCP_QUOTA__DAILY_BUDGET": "1000",
        "YTMCP_QUOTA__MACHINE_DAILY_BUDGET": "300",
        "YTMCP_QUOTA__SAFETY_RESERVE_PCT": "10",
    }
    settings = load_settings(env=env)
    clock = FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC), reset_tz=settings.quota.reset_tz)
    status = stub_quota_status(settings, clock)

    assert status.reserve == 100
    assert status.remaining == 900
    assert status.machine_remaining == 300


@pytest.mark.unit
def test_create_provider(tmp_path: Path) -> None:
    settings_fixture = load_settings(env={"YTMCP_PROVIDER": "fixture"})
    provider = create_provider(settings_fixture, fixture_dir=tmp_path)
    assert isinstance(provider, FixtureYouTubeProvider)
    assert isinstance(provider, YouTubeProvider)

    # Live and recording build without network; with no key and no OAuth every read
    # is refused with AUTH_REQUIRED before any HTTP request.
    settings_live = load_settings(env={"YTMCP_PROVIDER": "live"})
    live = create_provider(settings_live)
    assert isinstance(live, LiveYouTubeProvider)
    with pytest.raises(AuthRequired):
        live.get_videos(["abcdefghijk"])

    settings_rec = load_settings(env={"YTMCP_PROVIDER": "recording"})
    rec = create_provider(settings_rec, raw_dir=tmp_path / "raw")
    assert isinstance(rec, RecordingProvider)
    with pytest.raises(AuthRequired):
        rec.get_videos(["abcdefghijk"])
    assert not (tmp_path / "raw").exists() or not any((tmp_path / "raw").iterdir())

    bad_settings = load_settings(env={"YTMCP_PROVIDER": "fixture"})
    object.__setattr__(bad_settings, "provider", "unknown")
    with pytest.raises(ValueError, match="Unknown provider"):
        create_provider(bad_settings)


@pytest.mark.unit
def test_create_provider_passes_key_and_recorder(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    real = LiveTransport.from_settings

    def spy(settings: Any, **kwargs: Any) -> LiveTransport:
        seen.update(kwargs)
        return real(settings, **kwargs)

    monkeypatch.setattr(LiveTransport, "from_settings", staticmethod(spy))

    def recorder(endpoint: str, units: int) -> None:
        return None

    settings = load_settings(env={"YTMCP_PROVIDER": "live"})
    create_provider(settings, api_key="dummy-key", quota_recorder=recorder)
    assert seen["api_key"] == "dummy-key"
    assert seen["quota_recorder"] is recorder


@pytest.mark.unit
def test_build_runtime_live_reads_key_and_records_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    real = LiveTransport.from_settings

    def spy(settings: Any, **kwargs: Any) -> LiveTransport:
        seen.update(kwargs)
        return real(settings, **kwargs)

    monkeypatch.setattr(LiveTransport, "from_settings", staticmethod(spy))
    monkeypatch.setenv("YT_API_KEY", "dummy-key")
    settings = load_settings(env={"YTMCP_PROVIDER": "live", "YTMCP_DATA_DIR": str(tmp_path)})
    rt = build_runtime(settings, clock=FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC)))
    try:
        assert isinstance(rt.provider, LiveYouTubeProvider)
        assert seen["api_key"] == "dummy-key"
        seen["quota_recorder"]("videos_list", 1)
        assert rt.guard.status().used_today == 1
    finally:
        rt.conn.close()


@pytest.mark.unit
def test_build_runtime_live_without_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YT_API_KEY", raising=False)
    settings = load_settings(env={"YTMCP_PROVIDER": "live", "YTMCP_DATA_DIR": str(tmp_path)})
    rt = build_runtime(settings)
    try:
        with pytest.raises(AuthRequired):
            rt.provider.get_videos(["abcdefghijk"])
    finally:
        rt.conn.close()


@pytest.mark.unit
def test_default_fixture_dir() -> None:
    assert DEFAULT_FIXTURE_DIR.parts[-3:] == ("tests", "fixtures", "youtube")


@pytest.mark.unit
def test_build_server_registers_tools(tmp_path: Path) -> None:
    settings = load_settings(env={"YTMCP_DATA_DIR": str(tmp_path)})
    clock1 = FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))
    clock2 = FakeClock(datetime(2026, 1, 15, 12, 0, tzinfo=UTC))

    s1 = build_server(settings, clock1)
    s2 = build_server(settings, clock2)

    assert s1 is not s2
    assert len(TOOL_REGISTRARS) == 9

    tools = asyncio.run(s1.list_tools())
    assert sorted(t.name for t in tools) == [
        "analyse_engagement",
        "confirm_playlist",
        "find_similar_channels",
        "find_similar_videos",
        "get_auth_status",
        "get_quota_status",
        "propose_playlist",
        "recommend_videos",
        "summarise_video",
    ]

    tool = next(t for t in tools if t.name == "get_quota_status")
    assert tool.name == "get_quota_status"
    assert tool.description is not None
    assert tool.description.strip() != ""

    ann = tool.annotations
    assert ann is not None
    assert _get_hint(ann, "readOnlyHint", "read_only_hint") is True
    assert _get_hint(ann, "destructiveHint", "destructive_hint") is False
    assert _get_hint(ann, "idempotentHint", "idempotent_hint") is True
    assert _get_hint(ann, "openWorldHint", "open_world_hint") is False

    call_result = asyncio.run(s1.call_tool("get_quota_status", {}))
    is_err = (
        getattr(call_result, "isError", None)
        if getattr(call_result, "isError", None) is not None
        else getattr(call_result, "is_error", False)
    )
    assert is_err is False
    assert len(call_result.content) >= 1


@pytest.mark.unit
def test_main_runs_server(monkeypatch: pytest.MonkeyPatch) -> None:
    default_settings = load_settings(env={})

    class DummyServer:
        def __init__(self) -> None:
            self.run_calls = 0

        def run(self, transport: str = "stdio", **_kwargs: Any) -> None:
            assert transport == "stdio"
            self.run_calls += 1

    dummy_server = DummyServer()

    monkeypatch.setattr("ytmcp.__main__.load_settings", lambda: default_settings)
    monkeypatch.setattr("ytmcp.__main__.build_server", lambda _s: dummy_server)

    result = main()
    assert result is None
    assert dummy_server.run_calls == 1


@pytest.mark.unit
def test_main_reports_config_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def raise_config_error() -> Any:
        raise ConfigError("bad")

    monkeypatch.setattr("ytmcp.__main__.load_settings", raise_config_error)

    with pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "bad" in captured.err
    assert captured.out == ""
