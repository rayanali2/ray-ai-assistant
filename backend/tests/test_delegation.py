"""Deciding who answers, and handing over real work safely."""

import asyncio
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import Settings
from ray.core.addressing import asked_for, heard, read
from ray.core.jobs import get_runner
from ray.llm.base import (
    Completion,
    CompletionRequest,
    LimitWindow,
    LLMMessage,
    ProviderUnavailableError,
    RateLimitedError,
    ToolSpec,
    Usage,
)
from ray.llm.prompted_tools import ToolCallFilter, instructions
from ray.llm.providers.claude_cli import ClaudeCLIProvider, parse_usage
from ray.llm.providers.codex_cli import parse_rate_limits
from ray.llm.providers.devin_cli import DevinCLIProvider
from ray.llm.providers.grok_cli import GrokCLIProvider
from ray.llm.registry import CallRecord, ProviderRegistry, pinned_to
from ray.services import job_service, provider_service, workspace_service
from ray.services.errors import ServiceError
from ray.tools.manager import ToolContext, get_manager
from tests.fakes import FakeProvider
from tests.test_cli_providers import fake_cli

REQUEST = CompletionRequest(messages=[LLMMessage(role="user", content="hi")])


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Ask Grok what people are saying about the launch", ["grok_cli"]),
        ("Hey Ray, can you ask Claude to review this?", ["claude_cli"]),
        ("Grok, what's new?", ["grok_cli"]),
        ("Have Claude and ChatGPT compare these two designs", ["claude_cli", "codex_cli"]),
        ("ask claude, grok and devin which is best", ["claude_cli", "grok_cli", "devin_cli"]),
        ("Use Codex to fix the failing test", ["codex_cli"]),
        ("Send this to Gemini: summarise it", ["gemini"]),
        ("Summarise this paper using Gemini.", ["gemini"]),
        ("How does Claude pricing work?", []),
        ("I used ChatGPT yesterday", []),
        ("Use Claude API keys in my app", []),
        ("Tell me about grokking in neural networks", []),
        ("Ask my brother about dinner", []),
    ],
)
def test_only_a_clear_instruction_picks_a_provider(message: str, expected: list[str]) -> None:
    assert [entry.name for entry in asked_for(message)] == expected


@pytest.mark.parametrize(
    ("message", "task"),
    [
        ("Ask Claude and ChatGPT: is this better?", "is this better?"),
        ("Grok, what's new?", "what's new?"),
        ("Summarise this paper using Gemini.", "Summarise this paper"),
    ],
)
def test_the_task_is_passed_on_without_the_address(message: str, task: str) -> None:
    assert read(message).task == task


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Ask Grock what is new today.", ["grok_cli"]),
        ("Asked Devon to plan the login page", ["devin_cli"]),
        ("Hey Ray, ask claud to review this", ["claude_cli"]),
        ("Groq, what are people saying?", ["grok_cli"]),
        ("Ask anti-gravity for a summary", ["antigravity_cli"]),
        ("Ask Neon for a summary", ["antigravity_cli"]),
        ("Ask Gemini Neon to plan this", ["antigravity_cli"]),
        ("Ask Gemini to plan this", ["gemini"]),
        ("Is neon a noble gas?", []),
        ("Devon is visiting on Sunday", []),
        ("What time is dinner with Devon?", []),
    ],
)
def test_names_misheard_in_speech_still_reach_the_right_provider(
    message: str, expected: list[str]
) -> None:
    assert [entry.name for entry in asked_for(heard(message))] == expected


TOOL = ToolSpec(
    name="tasks.list",
    description="List tasks.",
    parameters={"properties": {"status": {"type": "string"}}, "required": ["status"]},
)


@pytest.mark.parametrize("size", [1, 3, 7, 1000])
@pytest.mark.parametrize(
    ("reply", "prose", "calls"),
    [
        ('{"tool": "tasks.list", "arguments": {"status": "open"}}', "", ["tasks.list"]),
        ('```json\n{"tool": "tasks.list", "arguments": {}}\n```', "", ["tasks.list"]),
        ('Let me look.\n{"tool":"tasks.list"}', "Let me look.", ["tasks.list"]),
        ('{"tool":"tasks.list"}\n{"tool":"tasks.list"}', "", ["tasks.list"] * 2),
        ('{"tool": "made.up", "arguments": {}}', '{"tool": "made.up", "arguments": {}}', []),
        ("Plain answer.\nSecond line.", "Plain answer.\nSecond line.", []),
        (
            'Use this:\n```json\n{"a": 1}\n```\nDone.',
            'Use this:\n```json\n{"a": 1}\n```\nDone.',
            [],
        ),
        ("- one\n- two\n", "- one\n- two\n", []),
    ],
)
def test_tool_requests_are_lifted_out_of_text_however_it_is_split(
    reply: str, prose: str, calls: list[str], size: int
) -> None:
    reader = ToolCallFilter([TOOL])
    seen = "".join(reader.feed(reply[i : i + size]) for i in range(0, len(reply), size))
    rest, found = reader.finish()
    assert seen + rest == prose
    assert [call.name for call in found] == calls


def test_tools_are_described_compactly() -> None:
    assert "- tasks.list(status*: string): List tasks." in instructions([TOOL])


def test_claude_usage_report_is_parsed_with_its_time_zone() -> None:
    text = (
        "Current session: 31% used · 4h 12m of 5h · resets Dec 19 at 6:50am (America/Toronto)\n"
        "Current week (all models): 35% used · day 7 of 7 · resets Jan 2 at 9am (America/Toronto)\n"
    )
    session, week = parse_usage(text, datetime(2026, 12, 19, 10, tzinfo=UTC))
    assert (session.used_percent, week.used_percent) == (31, 35)
    assert session.resets_at == datetime(2026, 12, 19, 11, 50, tzinfo=UTC)
    assert week.resets_at == datetime(2027, 1, 2, 14, tzinfo=UTC)
    assert parse_usage("nothing to see", datetime.now(UTC)) == []


def test_claude_stream_reports_limits_and_cost() -> None:
    provider = ClaudeCLIProvider()
    windows = {"five_hour": {"utilization": 0.15, "resetsAt": 1797695400}, "odd": "shape"}
    event = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": windows}}
    assert [(w.key, w.used_percent) for w in provider.limits(event)] == [("five_hour", 15)]
    usage = {
        "input_tokens": 2,
        "cache_creation_input_tokens": 600,
        "cache_read_input_tokens": 100,
        "output_tokens": 9,
    }
    result = {"type": "result", "usage": usage, "modelUsage": {"claude-x": {}}}
    assert provider.usage(result) == Usage(702, 100, 9, "claude-x")


def test_codex_rate_limits_are_parsed_and_junk_is_ignored() -> None:
    primary = {"usedPercent": 2, "windowDurationMins": 300, "resetsAt": 1797695222}
    found = parse_rate_limits({"rateLimits": {"primary": primary, "secondary": None}})
    assert [(w.label, w.used_percent) for w in found] == [("Five-hour session", 2)]
    assert parse_rate_limits(None) == []


def test_conversation_uses_the_small_model_and_delegated_work_does_not() -> None:
    provider = ClaudeCLIProvider(model="", quick_model="haiku")
    thorough = CompletionRequest(messages=REQUEST.messages, effort="thorough")
    assert "haiku" in provider.arguments(REQUEST)
    assert "--model" not in provider.arguments(thorough)


async def test_grok_and_devin_output_is_read(tmp_path: Path) -> None:
    lines = [
        '{"type":"thought","data":"private"}',
        '{"type":"text","data":"Hel"}',
        '{"type":"text","data":"lo"}',
        '{"type":"end","usage":{"input_tokens":5,"cache_read_input_tokens":3,"output_tokens":2}}',
    ]
    body = "sys.stdin.read()\n" + "\n".join(f"print({line!r})" for line in lines)
    grok = await GrokCLIProvider(binary=fake_cli(tmp_path, body)).complete(REQUEST)
    assert (grok.text, grok.input_tokens, grok.output_tokens) == ("Hello", 8, 2)

    body = "assert 'user: hi' in sys.stdin.read(); print('Line one'); print(); print('Line two')"
    devin = await DevinCLIProvider(binary=fake_cli(tmp_path, body)).complete(REQUEST)
    assert devin.text.strip() == "Line one\n\nLine two"
    # It does not say what it cost, so neither does Ray.
    assert devin.input_tokens is None


def test_vendor_programs_never_see_rays_secrets_or_an_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("RAY_API_TOKEN", "RAY_NOTION_TOKEN", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "secret")
    environment = GrokCLIProvider(binary="grok").process_environment()
    assert "secret" not in environment.values()
    assert environment["PATH"] and environment["GROK_CLAUDE_MCPS_ENABLED"] == "false"


def _events(*events: dict[str, object]) -> str:
    return "import sys, json; sys.stdin.read()\n" + "".join(
        f"print(json.dumps({event!r}))\n" for event in events
    )


async def test_a_remark_before_searching_is_not_the_answer(tmp_path: Path) -> None:
    body = _events(
        {"type": "text", "data": "I'll look that up."},
        {"type": "tool_call", "title": "Web search:"},
        {"type": "text", "data": "It "},
        {"type": "text", "data": "launched."},
        {"type": "end", "stopReason": "end_turn"},
    )
    answer = await GrokCLIProvider(binary=fake_cli(tmp_path, body)).complete(REQUEST)
    assert answer.text == "It launched."


async def test_a_cancelled_run_is_a_failure_and_not_an_answer(tmp_path: Path) -> None:
    body = _events(
        {"type": "text", "data": "I'll look that up."},
        {"type": "tool_call", "title": "web_fetch"},
        {"type": "end", "stopReason": "cancelled"},
    )
    with pytest.raises(ProviderUnavailableError, match="before it finished"):
        await GrokCLIProvider(binary=fake_cli(tmp_path, body)).complete(REQUEST)


async def test_running_out_of_allowance_is_told_apart_and_not_quoted(tmp_path: Path) -> None:
    body = "sys.stdin.read(); print('usage limit reached token=abc', file=sys.stderr); sys.exit(1)"
    with pytest.raises(RateLimitedError) as failure:
        await GrokCLIProvider(binary=fake_cli(tmp_path, body)).complete(REQUEST)
    assert "abc" not in str(failure.value)


# -- the ledger ---------------------------------------------------------------


def _record(provider: str, *, ok: bool = True, **extra: object) -> CallRecord:
    values: dict[str, object] = {"purpose": "agent", "duration_ms": 5, "started_at": _now()}
    return CallRecord(provider=provider, ok=ok, **(values | extra))  # type: ignore[arg-type]


def _now() -> datetime:
    return datetime.now(UTC)


async def test_connected_means_the_last_real_request_worked(session: AsyncSession) -> None:
    registry = ProviderRegistry(Settings(grok_cli_binary="python3", devin_cli_binary="absent"))

    async def state(name: str) -> str:
        listed = await provider_service.list_providers(session, registry)
        return next(p.state for p in listed if p.name == name)

    assert await state("grok_cli") == "untested"
    assert await state("devin_cli") == "not_set_up"
    await provider_service.record_call(session, _record("grok_cli"))
    assert await state("grok_cli") == "connected"
    later = _now() + timedelta(seconds=1)
    await provider_service.record_call(
        session, _record("grok_cli", ok=False, error="stopped", started_at=later)
    )
    assert await state("grok_cli") == "connected", "interrupting a call is not its failure"
    await provider_service.record_call(
        session, _record("grok_cli", ok=False, error="down", started_at=later)
    )
    assert await state("grok_cli") == "failing"


async def test_usage_counts_only_reported_tokens(session: AsyncSession) -> None:
    await provider_service.record_call(session, _record("claude_cli", usage=Usage(100, 40, 10)))
    await provider_service.record_call(session, _record("claude_cli", ok=False, error="down"))
    await provider_service.record_call(session, _record("devin_cli"))
    report = await provider_service.usage(session, days=7)
    assert len(report.days) == 7
    assert report.days[-1].tokens == {"claude_cli": 110}
    assert report.days[-1].calls == {"claude_cli": 2, "devin_cli": 1}
    claude, devin = report.providers
    assert (claude.input_tokens, claude.cached_tokens, claude.failed) == (100, 40, 1)
    assert (devin.input_tokens, devin.uncounted_calls) == (0, 1)


async def test_limits_replace_each_other_and_expire(session: AsyncSession) -> None:
    registry = ProviderRegistry(Settings())
    past, future = _now() - timedelta(hours=1), _now() + timedelta(hours=1)
    for used in (10, 60):
        windows = (
            LimitWindow("five_hour", "Five-hour session", 99, past),
            LimitWindow("seven_day", "Week", used, future),
        )
        await provider_service.record_call(session, _record("claude_cli", limits=windows))
    claude = (await provider_service.list_providers(session, registry))[0]
    # The expired window says nothing about now, so it is not the one shown first.
    assert [(w.key, w.used_percent, w.expired) for w in claude.limits] == [
        ("seven_day", 60, False),
        ("five_hour", 99, True),
    ]


async def test_limit_entered_by_hand_is_marked_and_only_where_none_is_reported(
    auth_client: AsyncClient,
) -> None:
    saved = (await auth_client.put("/providers/devin_cli/limit", json={"used_percent": 40})).json()
    assert [(w["used_percent"], w["source"]) for w in saved["limits"]] == [(40, "manual")]
    refused = await auth_client.put("/providers/claude_cli/limit", json={"used_percent": 1})
    assert refused.status_code == 409
    assert (
        await auth_client.put("/providers/x/limit", json={"used_percent": 1})
    ).status_code == 404
    assert (await auth_client.get("/providers/usage")).status_code == 200


async def test_provider_endpoints_need_the_token(client: AsyncClient) -> None:
    assert (await client.get("/providers")).status_code == 401
    assert (await client.post("/providers/grok_cli/verify")).status_code == 401


async def test_chat_rejects_a_provider_it_does_not_know(auth_client: AsyncClient) -> None:
    response = await auth_client.post("/chat/message", json={"message": "hi", "provider": "nope"})
    assert response.status_code == 422


# -- working in a project -----------------------------------------------------


@pytest.fixture
async def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "code" / "Demo App"
    path.mkdir(parents=True)
    (path / "main.py").write_text("print('old')\n")
    (path / ".gitignore").write_text(".env\n")
    (path / ".env").write_text("SECRET=1\n")
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    for command in (
        ("init", "-q"),
        ("add", "."),
        (*identity, "commit", "-qm", "first"),
    ):
        process = await asyncio.create_subprocess_exec("git", "-C", str(path), *command)
        assert await process.wait() == 0
    settings = Settings(project_roots=[str(tmp_path / "code")], data_dir=tmp_path / "data")
    monkeypatch.setattr(workspace_service, "get_settings", lambda: settings)
    return path


class Worker(FakeProvider):
    """Stands in for a coding agent: looks at its workspace, and edits if allowed."""

    def __init__(self, *, edits: bool) -> None:
        super().__init__(name="claude_cli")
        self._edits = edits
        self.saw: list[str] = []

    async def complete(self, request: CompletionRequest) -> Completion:
        assert request.workspace is not None
        self.saw = sorted(p.name for p in request.workspace.iterdir())
        if self._edits and request.can_edit:
            (request.workspace / "main.py").write_text("print('new')\n")
            (request.workspace / "extra.py").write_text("x = 1\n")
        return Completion(text="done", provider=self.name, model="m")


def _use(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> None:
    registry = ProviderRegistry(Settings())
    registry.register("claude_cli", provider)
    monkeypatch.setattr("ray.tools.provider_tools.get_registry", lambda: registry)
    monkeypatch.setattr("ray.core.work.get_registry", lambda: registry)


async def _branches(repository: Path) -> str:
    return await workspace_service._git(repository, "branch", "--list", "ray/*")


async def test_changing_a_project_is_one_durable_job_that_leaves_the_checkout_alone(
    repository: Path,
    session: AsyncSession,
    user_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = Worker(edits=True)
    _use(monkeypatch, worker)
    context = ToolContext(session=session, user_id=user_id, request="please fix the greeting")
    arguments: dict[str, object] = {
        "project": "demo app",
        "title": "New message",
        "task": "Update the message",
        "provider": "Claude",
    }
    with pinned_to("claude_cli"):
        asked = await get_manager().invoke(context, "providers.change_project", arguments)
    assert asked.status == "pending_approval" and asked.invocation_id
    assert str(asked.data["summary"]).startswith("Let Claude")
    assert worker.saw == [] and not await _branches(repository)

    done = await get_manager().execute_approved(session, user_id, asked.invocation_id)
    assert done and done.ok, done
    assert await get_manager().execute_approved(session, user_id, asked.invocation_id) is None
    job_id = uuid.UUID(str(done.data["job"]))
    await get_runner().wait(job_id)

    job = await job_service.get(session, job_id)
    assert job.state == "done", (job.activity, job.error)
    assert job.request == "please fix the greeting"
    assert job.evidence["files"] == ["extra.py", "main.py"] and job.evidence["commit"]
    assert job.branch in await _branches(repository)
    assert (repository / "main.py").read_text() == "print('old')\n"
    assert not (repository / "extra.py").exists()
    assert ".env" not in worker.saw
    assert len(await job_service.recent(session, user_id)) == 1


async def test_a_job_that_changed_nothing_leaves_no_branch(
    repository: Path, session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, Worker(edits=False))
    with pinned_to("claude_cli"):
        asked = await get_manager().invoke(
            ToolContext(session=session, user_id=user_id),
            "providers.change_project",
            {"project": "Demo App", "title": "Look", "task": "Look"},
        )
    assert asked.invocation_id
    done = await get_manager().execute_approved(session, user_id, asked.invocation_id)
    assert done and done.ok
    await get_runner().wait(uuid.UUID(str(done.data["job"])))
    assert not await _branches(repository)


async def test_the_provider_that_was_approved_is_the_one_that_works(
    repository: Path, session: AsyncSession, user_id: uuid.UUID
) -> None:
    """Approval arrives in a later request, when nobody is being asked by name."""
    call = {"project": "Demo App", "title": "Tidy", "task": "Tidy", "provider": "claude_cli"}
    with pinned_to("codex_cli"):
        asked = await get_manager().invoke(
            ToolContext(session=session, user_id=user_id), "providers.change_project", call
        )
    payload = asked.data["payload"]
    assert isinstance(payload, dict)
    assert payload["provider"] == "codex_cli" and payload["route"]["pinned"]
    assert "Let ChatGPT" in str(asked.data["summary"])

    named = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id, request="Codex with high effort: tidy up"),
        "providers.change_project",
        call,
    )
    payload = named.data["payload"]
    assert isinstance(payload, dict)
    assert (payload["provider"], payload["route"]["effort"]) == ("codex_cli", "high")


async def test_reviewing_a_project_needs_no_approval_and_leaves_nothing_behind(
    repository: Path,
    session: AsyncSession,
    user_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = Worker(edits=True)
    _use(monkeypatch, worker)
    result = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "providers.review_project",
        {"project": "Demo App", "task": "What does it print?"},
    )
    assert result.ok and result.data["answer"] == "done"
    assert "main.py" in worker.saw and ".env" not in worker.saw
    worktrees = await workspace_service._git(repository, "worktree", "list")
    assert len(worktrees.splitlines()) == 1


async def test_a_provider_without_a_sandbox_is_not_given_a_project(
    repository: Path, session: AsyncSession, user_id: uuid.UUID
) -> None:
    result = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "providers.review_project",
        {"project": "Demo App", "task": "Look", "provider": "grok_cli"},
    )
    assert result.status == "failed" and "cannot work in a project" in result.error


async def test_failed_delegation_is_reported_as_failed(
    session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = ProviderUnavailableError("down", provider="claude_cli")
    _use(monkeypatch, FakeProvider(name="claude_cli", fail_with=failure))
    result = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "providers.ask",
        {"providers": ["Claude"], "task": "hi"},
    )
    assert result.data["results"] == [{"provider": "Claude", "ok": False, "error": "down"}]


async def test_a_lost_copy_is_rebuilt_and_a_moved_one_is_refused(repository: Path) -> None:
    checkout = await workspace_service.open_checkout(repository)
    (checkout.directory / "new.txt").write_text("kept\n")
    saved = await workspace_service.commit(checkout, "work")
    shutil.rmtree(checkout.directory)
    again = await workspace_service.open_checkout(
        repository, directory=str(checkout.directory), branch=checkout.branch, base=checkout.base
    )
    assert again == checkout
    assert (again.directory / "new.txt").read_text() == "kept\n"
    await workspace_service._git(again.directory, "switch", "-q", "--detach", saved)
    with pytest.raises(ServiceError, match="was moved"):
        await workspace_service.diff(again)
