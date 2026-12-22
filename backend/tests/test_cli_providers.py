"""Official stream-json/JSONL event shapes, exercised through real fake processes."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from ray.agents.base import AgentContext, AgentFinished
from ray.agents.planning import PlanningAgent
from ray.config import Settings
from ray.llm.base import CompletionRequest, LLMError, LLMMessage, ProviderUnavailableError, ToolSpec
from ray.llm.providers.antigravity_cli import AntigravityCLIProvider, parse_usage
from ray.llm.providers.claude_cli import ClaudeCLIProvider
from ray.llm.providers.codex_cli import CodexCLIProvider
from ray.llm.providers.devin_cli import DevinCLIProvider
from ray.llm.providers.grok_cli import GrokCLIProvider
from ray.llm.registry import ProviderRegistry
from ray.tools.manager import AgentToolbox, ToolContext, get_manager
from tests.fakes import FakeProvider

REQUEST = CompletionRequest(
    system="You are Ray.",
    messages=[
        LLMMessage(role="assistant", content="Earlier"),
        LLMMessage(role="user", content="hi"),
    ],
    tools=[ToolSpec(name="edit", description="Do not execute", parameters={})],
)
CLAUDE_EVENTS = [
    {"type": "system", "subtype": "init"},
    {
        "type": "stream_event",
        "event": {
            "type": "content_block_delta",
            "delta": {"type": "thinking_delta", "thinking": "private reasoning"},
        },
    },
    {
        "type": "stream_event",
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hello"}},
    },
    {
        "type": "stream_event",
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": " Ray"}},
    },
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello Ray"}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result": "Hello Ray"},
]
CODEX_EVENTS = [
    {"type": "thread.started", "thread_id": "test"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "0", "type": "reasoning", "text": "private"}},
    {"type": "item.started", "item": {"id": "1", "type": "agent_message", "text": "Hello"}},
    {"type": "item.completed", "item": {"id": "1", "type": "agent_message", "text": "Hello Ray"}},
    {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}},
]


def fake_cli(tmp_path, body):
    binary = tmp_path / "fake-cli"
    # Codex is asked for its app server first. Without one, each call is its own process.
    older = "if sys.argv[1:2] in (['app-server'], ['debug']): sys.exit(2)\n"
    binary.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n{older}" + body)
    binary.chmod(0o755)
    return str(binary)


@pytest.mark.parametrize(
    ("cls", "events"),
    [
        (ClaudeCLIProvider, CLAUDE_EVENTS),
        (CodexCLIProvider, CODEX_EVENTS),
    ],
)
async def test_cli_complete_and_stream(tmp_path, cls, events):
    capture = tmp_path / "capture.json"
    binary = fake_cli(
        tmp_path,
        f"from pathlib import Path\nPath({str(capture)!r}).write_text(json.dumps("
        "{'args': sys.argv[1:], 'prompt': sys.stdin.read(), 'cwd': os.getcwd()}))\n"
        + "\n".join(f"print({json.dumps(event)!r}, flush=True)" for event in events),
    )
    provider = cls(binary=binary, model="chosen")
    assert provider.info().configured
    assert provider.supports_tools()
    completion = await provider.complete(REQUEST)
    assert completion.text == "Hello Ray"
    assert completion.tool_calls == ()
    assert completion.model == "chosen"
    chunks = [chunk async for chunk in provider.stream(REQUEST)]
    assert "".join(chunk.text for chunk in chunks) == "Hello Ray"
    assert chunks[-1].is_final
    invocation = json.loads(capture.read_text())
    assert "assistant: Earlier" in invocation["prompt"]
    assert "user: hi" in invocation["prompt"]
    assert invocation["cwd"] != str(tmp_path)
    assert "chosen" in invocation["args"]
    if cls is ClaudeCLIProvider:
        args = invocation["args"]
        assert args[args.index("--tools") + 1] == ""
        # The system text can hold private notes, and a command line is readable by all.
        assert not any(REQUEST.system in arg for arg in args)
        assert "--system-prompt-file" in args
        assert "You are Ray." not in invocation["prompt"]
        assert "--strict-mcp-config" in args
        assert "--disable-slash-commands" in args
    else:
        assert "system: You are Ray." in invocation["prompt"]
        assert "read-only" in invocation["args"]
        assert "--skip-git-repo-check" in invocation["args"]
        assert "--ignore-user-config" in invocation["args"]


@pytest.mark.parametrize("cls", [ClaudeCLIProvider, CodexCLIProvider])
@pytest.mark.parametrize(
    "body",
    [
        "sys.stdin.read(); sys.exit(7)",
        "sys.stdin.read(); print('Not logged in', file=sys.stderr)",
        "sys.stdin.read(); time.sleep(5)",
        "sys.stdin.read(); print('not json')",
        "sys.stdin.read()",
        "sys.stdin.read(); "
        "print(json.dumps({'type':'error', 'message':'authentication required'}))",
        "sys.stdin.read(); print(json.dumps({'type':'turn.failed','error':{'message':'failed'}}))",
    ],
)
async def test_a_cli_fault_is_shown_and_only_a_missing_sign_in_hands_over(tmp_path, cls, body):
    # Only the one that hangs should meet the limit, however busy the machine is.
    limit = 0.6 if "sleep" in body else 15
    provider = cls(binary=fake_cli(tmp_path, body), timeout_seconds=limit)
    with pytest.raises(ProviderUnavailableError) as failure:
        await provider.complete(REQUEST)
    if "logged in" in body or "authentication" in body:
        assert provider.login_command in str(failure.value)
    registry = ProviderRegistry(
        Settings(_env_file=None, llm_provider=provider.name, llm_fallback_provider="ollama")
    )
    registry.register(provider.name, provider)
    registry.register("ollama", FakeProvider(["from ollama"], name="ollama"))
    if provider.login_command in str(failure.value):
        assert (await registry.complete(REQUEST)).provider == "ollama"
        chunks = [chunk async for chunk in registry.stream(REQUEST)]
        assert "".join(chunk.text for chunk in chunks) == "from ollama"
    else:
        with pytest.raises(ProviderUnavailableError):
            await registry.complete(REQUEST)
        with pytest.raises(ProviderUnavailableError):
            _ = [chunk async for chunk in registry.stream(REQUEST)]


@pytest.mark.parametrize("cls", [ClaudeCLIProvider, CodexCLIProvider])
async def test_missing_binary(tmp_path, cls):
    provider = cls(binary=str(tmp_path / "absent"))
    assert not provider.info().configured
    with pytest.raises(ProviderUnavailableError, match="not installed"):
        await provider.complete(REQUEST)


async def test_claude_result_without_partial_events(tmp_path):
    provider = ClaudeCLIProvider(
        binary=fake_cli(
            tmp_path,
            "sys.stdin.read(); print(json.dumps({'type':'result','result':'Hi','is_error':False}))",
        )
    )
    assert (await provider.complete(REQUEST)).text == "Hi"


async def test_codex_progress_remarks_are_not_part_of_the_answer(tmp_path):
    remark = {"type": "agent_message", "text": "I will look at the files."}
    events = [{"type": "item.completed", "item": remark}, *CODEX_EVENTS]
    body = "sys.stdin.read()\n" + "\n".join(f"print({json.dumps(e)!r})" for e in events)
    provider = CodexCLIProvider(binary=fake_cli(tmp_path, body))
    assert (await provider.complete(REQUEST)).text == "Hello Ray"


def test_codex_has_a_shell_only_when_it_is_given_a_project(tmp_path):
    chat = CodexCLIProvider().arguments(REQUEST)
    work = CodexCLIProvider().arguments(CompletionRequest(messages=[], workspace=tmp_path))
    assert "shell_tool" in chat and "shell_tool" not in work
    assert "workspace-write" not in chat + work


async def test_text_arrives_before_process_exit_and_no_midstream_fallback(tmp_path):
    event = CLAUDE_EVENTS[2]
    provider = ClaudeCLIProvider(
        binary=fake_cli(
            tmp_path, f"sys.stdin.read(); print({json.dumps(event)!r}, flush=True); time.sleep(20)"
        ),
        # Long enough for the process to start on a busy machine, short of its own end.
        timeout_seconds=3,
    )
    registry = ProviderRegistry(
        Settings(_env_file=None, llm_provider=provider.name, llm_fallback_provider="mock")
    )
    registry.register(provider.name, provider)
    stream = registry.stream(REQUEST)
    assert (await anext(stream)).text.startswith("Hello")
    with pytest.raises(ProviderUnavailableError):
        await anext(stream)


@pytest.mark.parametrize(
    ("fallback", "expected"),
    [
        ("ollama", ("gemini", "ollama")),
        (
            " claude_cli, codex_cli,ollama,claude_cli ",
            ("gemini", "claude_cli", "codex_cli", "ollama"),
        ),
        ("mock,codex_cli,mock", ("gemini", "codex_cli")),
        ("", ("gemini",)),
        (None, ("gemini",)),
    ],
)
def test_csv_chain(fallback, expected):
    settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        llm_fallback_provider=fallback,
        llm_router_provider="codex_cli",
    )
    registry = ProviderRegistry(settings)
    assert registry.chain() == expected
    assert registry.chain("router")[0] == "codex_cli"


def test_unknown_csv_provider_rejected():
    with pytest.raises(ValidationError, match="Unknown LLM fallback"):
        Settings(_env_file=None, llm_fallback_provider="claude_cli,typo")


@pytest.mark.parametrize(
    ("cls", "events"),
    [
        (ClaudeCLIProvider, CLAUDE_EVENTS),
        (CodexCLIProvider, CODEX_EVENTS),
    ],
)
async def test_tool_agent_answers_in_prose_without_a_tool(tmp_path, cls, events, session, user_id):
    provider = cls(
        binary=fake_cli(
            tmp_path,
            "sys.stdin.read()\n"
            + "\n".join(f"print({json.dumps(event)!r}, flush=True)" for event in events),
        )
    )
    registry = ProviderRegistry(
        Settings(_env_file=None, llm_provider=provider.name, llm_fallback_provider=None)
    )
    registry.register(provider.name, provider)
    ctx = AgentContext(
        user_id=user_id,
        user_name="Test",
        message="Plan my week",
        history=[],
        tools=AgentToolbox(get_manager(), ToolContext(session=session, user_id=user_id)),
    )
    events = [event async for event in PlanningAgent(registry).run(ctx)]
    assert any(
        isinstance(event, AgentFinished) and event.content == "Hello Ray" for event in events
    )
    assert not ctx.tools.results


def test_claude_gets_its_system_text_and_tools_in_a_file(tmp_path: Path) -> None:
    flag, path = ClaudeCLIProvider().prepare(tmp_path, REQUEST)
    system = Path(path).read_text()
    assert flag == "--system-prompt-file"
    assert system.startswith(REQUEST.system) and "- edit()" in system


def test_devin_gets_its_own_settings_without_the_owners_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = tmp_path / "config.json"
    user.write_text(
        '{"version": 1, "devin": {"org_id": "o"}, "local_tools_bypass_permissions": true}'
    )
    monkeypatch.setattr("ray.llm.providers.devin_cli.USER_CONFIG", user)
    provider = DevinCLIProvider(binary="devin", model="", timeout_seconds=5)
    flag, path = provider.prepare(tmp_path, REQUEST)
    config = json.loads(Path(path).read_text())
    assert flag == "--config"
    assert config["devin"] == {"org_id": "o"}
    assert not any(config["read_config_from"].values())
    assert "Read(**)" in config["permissions"]["deny"]
    # An owner who lets Devin do anything in their own terminal has not said so for Ray.
    assert config["local_tools_bypass_permissions"] is False
    assert json.loads(user.read_text())["local_tools_bypass_permissions"] is True


def test_grok_does_not_read_other_agents_personal_setup() -> None:
    assert GrokCLIProvider.environment["GROK_CLAUDE_AGENTS_ENABLED"] == "false"
    assert GrokCLIProvider.environment["GROK_CLAUDE_MCPS_ENABLED"] == "false"


ANTIGRAVITY_EVENTS = [
    {"event": "init", "init": {"tools": []}},
    {"event": "step_update", "step_update": {"step_type": "user_input", "state": "DONE"}},
    {
        "event": "step_update",
        "step_update": {"step_type": "agent_response", "state": "ACTIVE", "text_delta": "Hello"},
    },
    {
        "event": "step_update",
        "step_update": {"step_type": "agent_response", "state": "DONE", "text_delta": " Ray"},
    },
    {
        "event": "result",
        "result": {
            "status": "SUCCESS",
            "response": "Hello Ray",
            "usage": {"input_tokens": 10, "cache_read_tokens": 30, "output_tokens": 2},
        },
    },
]


async def test_antigravity_answers_without_tools_credits_or_a_visible_prompt(
    tmp_path: Path,
) -> None:
    capture = tmp_path / "capture.json"
    binary = fake_cli(
        tmp_path,
        f"open({str(capture)!r}, 'w').write(json.dumps([sys.argv[1:], sys.stdin.read()]))\n"
        + "\n".join(f"print({json.dumps(event)!r})" for event in ANTIGRAVITY_EVENTS),
    )
    completion = await AntigravityCLIProvider(binary=binary, model="neon").complete(REQUEST)
    assert completion.text == "Hello Ray"
    assert (completion.input_tokens, completion.cached_tokens, completion.output_tokens) == (
        40,
        30,
        2,
    )
    args, sent = json.loads(capture.read_text())
    assert "user: hi" in json.loads(sent)["message"]["content"]
    assert not any("You are Ray." in arg for arg in args)
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["useG1Credits"] is False
    assert {"read_file(*)", "write_file(*)", "command(*)"} <= set(settings["permissions"]["deny"])


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ({"status": "ERROR", "error": "Please sign in"}, "agy login"),
        ({"status": "ERROR", "error": "quota exhausted"}, "out of allowance"),
        ({"status": "SUCCESS", "response": ""}, "without an answer"),
    ],
)
async def test_antigravity_says_why_it_did_not_answer(
    tmp_path: Path, result: dict[str, str], expected: str
) -> None:
    event = json.dumps({"event": "result", "result": result})
    binary = fake_cli(tmp_path, f"sys.stdin.read(); print({event!r})")
    with pytest.raises(LLMError, match=expected):
        await AntigravityCLIProvider(binary=binary).complete(REQUEST)


async def test_antigravity_reports_the_gemini_allowance(tmp_path: Path) -> None:
    def bucket(key: str, left: float, resets: str | None = None) -> dict[str, object]:
        return {"id": key, "remaining_fraction": left} | ({"reset_time": resets} if resets else {})

    groups = [
        {"buckets": [bucket("gemini-weekly", 0.962, "2026-12-23T02:10:50Z")]},
        {"buckets": [bucket("gemini-5h", 1), bucket("3p-weekly", 0.5)]},
    ]
    report = json.dumps({"command": {"data": {"groups": groups}}})
    binary = fake_cli(tmp_path, f"assert sys.argv[1:] == ['usage', '--json']; print({report!r})")
    week, session = await AntigravityCLIProvider(binary=binary).read_limits()
    assert (week.label, week.used_percent) == ("Week", 3.8)
    assert week.resets_at is not None and week.resets_at.day == 23
    assert (session.label, session.used_percent, session.resets_at) == (
        "Five-hour session",
        0,
        None,
    )
    assert parse_usage(None) == []


@pytest.mark.parametrize(
    ("model", "sent"), [("gemini-4-neon", True), ("gemini-4-neon-high", False)]
)
def test_antigravity_gets_one_effort_only(model: str, sent: bool) -> None:
    provider = AntigravityCLIProvider(binary="agy", model=model)
    assert ("--effort" in provider.arguments(replace(REQUEST, effort="quick"))) is sent
