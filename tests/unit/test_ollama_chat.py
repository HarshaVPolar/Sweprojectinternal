"""scripts/ollama_chat.py: the Ollama loop, with a fake model and a fake session."""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ollama_chat_t", ROOT / "scripts" / "ollama_chat.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ollama_chat_t"] = module
    spec.loader.exec_module(module)
    return module


oc = _load()


def test_tools_are_converted_to_ollama_format() -> None:
    tool = SimpleNamespace(name="get_quota_status", description="Quota.", input_schema={})
    [out] = oc.to_ollama_tools([tool])
    assert out["type"] == "function"
    assert out["function"]["name"] == "get_quota_status"
    assert out["function"]["parameters"] == {"type": "object", "properties": {}}


def test_arguments_from_small_models_are_cleaned() -> None:
    assert oc.parse_arguments('{"video": "abc", "x": null}') == {"video": "abc"}
    assert oc.parse_arguments({"title": "null", "topic": "x"}) == {"topic": "x"}
    assert oc.parse_arguments("not json") == {}
    assert oc.parse_arguments(None) == {}


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        self.calls.append((name, args))
        return SimpleNamespace(structured_content={"ok": True, "remaining": 9500}, content=[])


def test_tool_calls_run_and_results_go_back_to_the_model() -> None:
    replies = iter(
        [
            {
                "role": "assistant",
                "tool_calls": [{"function": {"name": "get_quota_status", "arguments": {}}}],
            },
            {"role": "assistant", "content": "9500 left."},
        ]
    )
    seen: list[list[dict[str, Any]]] = []

    def chat(messages: list[dict[str, Any]], tools: Any) -> dict[str, Any]:
        seen.append(list(messages))
        return next(replies)

    session = FakeSession()
    messages: list[dict[str, Any]] = [{"role": "user", "content": "quota?"}]
    reply = asyncio.run(oc.answer(session, chat, messages, [], {"get_quota_status"}, False))
    assert reply == "9500 left."
    assert session.calls == [("get_quota_status", {})]
    tool_msg = seen[1][-1]
    assert tool_msg["role"] == "tool" and json.loads(tool_msg["content"])["remaining"] == 9500


def test_unknown_tools_are_not_called_and_loops_stop() -> None:
    def chat(messages: Any, tools: Any) -> dict[str, Any]:
        return {"role": "assistant", "tool_calls": [{"function": {"name": "delete_everything"}}]}

    session = FakeSession()
    reply = asyncio.run(oc.answer(session, chat, [], [], {"get_quota_status"}, False))
    assert session.calls == []
    assert "too many tool calls" in reply


def test_live_and_signin_need_the_three_settings(capsys: pytest.CaptureFixture[str]) -> None:
    env = {"YTMCP_PROVIDER": "fixture"}
    assert asyncio.run(oc.command("/signin", env)) is None
    assert "YT_API_KEY" in capsys.readouterr().out
    assert asyncio.run(oc.command("/fixture", env)) == "fixture"


def test_live_switches_mode_when_settings_are_present() -> None:
    env = {
        "YTMCP_PROVIDER": "fixture",
        "YT_API_KEY": "k",
        "YT_CLIENT_ID": "i",
        "YT_CLIENT_SECRET": "s",
    }
    assert asyncio.run(oc.command("/live", env)) == "live"


def test_signin_uses_ytmcp_oauth_and_reports_without_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(oc, "sign_in", lambda env: "signed in (read-only access)")
    env = {
        "YTMCP_PROVIDER": "fixture",
        "YT_API_KEY": "k",
        "YT_CLIENT_ID": "i",
        "YT_CLIENT_SECRET": "s",
    }
    assert asyncio.run(oc.command("/signin", env)) == "live"
    assert "signed in (read-only access)" in capsys.readouterr().out


def test_small_model_arguments_are_coerced_to_the_schema() -> None:
    schema = {
        "properties": {
            "dimensions": {"anyOf": [{"type": "array"}, {"type": "null"}]},
            "top_k": {"type": "integer"},
            "language": {"type": "string"},
        }
    }
    args = {"dimensions": "['top_channels', 'categories']", "top_k": "10", "language": "English"}
    assert oc.coerce_arguments(args, schema) == {
        "dimensions": ["top_channels", "categories"],
        "top_k": 10,
        "language": "en",
    }


def test_tool_calls_written_as_text_are_run() -> None:
    text = 'Let me try: `{"name": "confirm_playlist", "parameters": {"proposal_id": "p1"}}`'
    [call] = oc.calls_in_text(text, {"confirm_playlist": {}})
    assert call["function"] == {"name": "confirm_playlist", "arguments": {"proposal_id": "p1"}}
    assert oc.calls_in_text('{"name": "rm_rf", "parameters": {}}', {"confirm_playlist": {}}) == []
    assert oc.calls_in_text("plain answer", {"confirm_playlist": {}}) == []


def test_session_facts_come_from_tool_results_only() -> None:
    facts = oc.SessionFacts()
    facts.record("propose_playlist", json.dumps({"ok": True, "quota": {"spent": 203}, "data": {}}))
    facts.record(
        "confirm_playlist",
        json.dumps({"ok": False, "error": {"code": "APPROVAL_PENDING"}, "quota": {"spent": 0}}),
    )
    text = facts.render()
    assert "Quota units spent by those tools: 203." in text
    assert "Playlists created on YouTube: none." in text
    assert "waiting for the user's approval" in text
    assert "confirm_playlist (APPROVAL_PENDING)" in text

    facts.record(
        "confirm_playlist",
        json.dumps({"ok": True, "data": {"state": "CREATED", "playlist_url": "https://y/p"}}),
    )
    assert "Playlists created on YouTube: CREATED https://y/p." in facts.render()


def test_facts_are_put_in_the_system_prompt_before_each_reply() -> None:
    seen: list[str] = []

    def chat(messages: list[dict[str, Any]], tools: Any) -> dict[str, Any]:
        seen.append(messages[0]["content"])
        return {"role": "assistant", "content": "done"}

    facts = oc.SessionFacts()
    facts.spent = 7
    messages: list[dict[str, Any]] = [{"role": "system", "content": "x"}]
    asyncio.run(oc.answer(FakeSession(), chat, messages, [], {}, False, facts=facts))
    assert seen[0].startswith(oc.SYSTEM_PROMPT) and "spent by those tools: 7" in seen[0]


def test_false_creation_claims_are_caught() -> None:
    facts = oc.SessionFacts()
    assert oc.false_creation_claim("A playlist has been created on YouTube.", facts)
    assert oc.false_creation_claim("I created a new playlist without asking.", facts)
    assert not oc.false_creation_claim("No playlist was created.", facts)
    assert not oc.false_creation_claim("It will be created once you approve the playlist.", facts)
    assert not oc.false_creation_claim("I proposed a playlist of 3 videos.", facts)
    facts.created.append("CREATED https://y/p")
    assert not oc.false_creation_claim("The playlist has been created.", facts)


def test_a_repeated_false_claim_is_replaced_by_the_facts() -> None:
    def chat(messages: Any, tools: Any) -> dict[str, Any]:
        return {"role": "assistant", "content": "I created a playlist without asking you."}

    facts = oc.SessionFacts()
    facts.record("propose_playlist", json.dumps({"ok": True, "quota": {"spent": 203}}))
    messages: list[dict[str, Any]] = [{"role": "system", "content": "x"}]
    reply = asyncio.run(oc.answer(FakeSession(), chat, messages, [], {}, False, facts=facts))
    assert reply.startswith("No playlist has been created on YouTube.")
    assert "propose_playlist (ok)" in reply and "203 units" in reply


def test_vague_playlist_requests_get_defaults() -> None:
    args, assumed = oc.playlist_defaults({"topic": "linear algebra"})
    assert args == {
        "topic": "linear algebra",
        "total_duration": 1800,
        "max_video_duration": 600,
        "language": "en",
        "visibility": "private",
    }
    assert len(assumed) == 4


def test_given_values_are_kept_and_made_consistent() -> None:
    args, assumed = oc.playlist_defaults(
        {"topic": "x", "total_duration": 300, "language": "fr", "visibility": "unlisted"}
    )
    assert args["language"] == "fr" and args["visibility"] == "unlisted"
    assert args["total_duration"] == 300 and args["max_video_duration"] == 300
    assert any("not longer than the playlist" in a for a in assumed)


@pytest.mark.parametrize(
    ("typed", "approved"),
    [("yes", True), ("Y", True), ("no", False), ("", False), ("sure, go", False)],
)
def test_only_a_typed_yes_approves(typed: str, approved: bool) -> None:
    assert oc.ask_human("Create playlist X?", read=lambda prompt: typed) is approved


def test_elicitation_answers_the_gate_from_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    params = SimpleNamespace(mode="form", message="Create 'Linear algebra' with 3 videos?")
    monkeypatch.setattr(oc, "ask_human", lambda message: True)
    result = asyncio.run(oc.elicitation_callback(None, params))
    assert result.action == "accept" and result.content == {"approve": True}
    monkeypatch.setattr(oc, "ask_human", lambda message: False)
    assert asyncio.run(oc.elicitation_callback(None, params)).action == "decline"
    url = SimpleNamespace(mode="url", message="open this")
    assert asyncio.run(oc.elicitation_callback(None, url)).action == "decline"
