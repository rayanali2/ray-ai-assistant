"""Conversation through Codex's app server, against a stand-in process. Never the account."""

import asyncio
import contextlib
import itertools
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest

from ray.agents.base import AgentContext, AgentFinished
from ray.agents.planning import PlanningAgent
from ray.config import Settings
from ray.llm.base import (
    Chunk,
    CompletionRequest,
    LLMMessage,
    NotSetUpError,
    ProviderUnavailableError,
    RateLimitedError,
    ToolCall,
    ToolSpec,
)
from ray.llm.providers.codex_cli import CodexCLIProvider
from ray.llm.registry import ProviderRegistry
from ray.tools.manager import AgentToolbox, ToolContext, get_manager
from tests.fake_app_server import FakeCodex, alive, eventually

TOOLS = [
    ToolSpec(name="tasks.list", description="List tasks", parameters={}),
    ToolSpec(name="plans.save", description="Save a plan", parameters={"type": "object"}),
]


def asking(text: str, *more: str, tools: bool = False) -> CompletionRequest:
    return CompletionRequest(
        system="You are Ray.",
        messages=[LLMMessage("user", text), *(LLMMessage("user", m) for m in more)],
        tools=TOOLS if tools else (),
    )


async def collect(provider: CodexCLIProvider, request: CompletionRequest) -> list[Chunk]:
    return [chunk async for chunk in provider.stream(request)]


def text_of(chunks: list[Chunk]) -> str:
    return "".join(chunk.text for chunk in chunks).strip()


def calls_of(chunks: list[Chunk]) -> list[ToolCall]:
    return [call for chunk in chunks for call in chunk.tool_calls]


@pytest.fixture
def codex(tmp_path: Path) -> FakeCodex:
    return FakeCodex(tmp_path)


@pytest.fixture
async def provider(codex: FakeCodex) -> AsyncIterator[CodexCLIProvider]:
    made = CodexCLIProvider(binary=str(codex.path), timeout_seconds=15)
    yield made
    await made.aclose()


async def test_words_arrive_as_they_are_written_with_usage_and_limits(codex, provider):
    chunks = await collect(provider, asking("hello there"))
    assert [c.text for c in chunks if c.text] == ["You ", "said ", "hello ", "there "]
    assert chunks[-1].is_final
    usage = next(c.usage for c in chunks if c.usage)
    assert (usage.input_tokens, usage.cached_tokens, usage.output_tokens) == (100, 40, 5)
    assert usage.model == "main"
    assert [w.used_percent for c in chunks for w in c.limits] == [12]
    done = await provider.complete(asking("again"))
    assert done.text.strip() == "You said again"
    assert (done.input_tokens, done.model) == (100, "main")


async def test_one_process_serves_every_turn_with_nothing_of_the_owners(
    codex, provider, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("RAY_SECRET", "x")
    await collect(provider, asking("one"))
    await collect(provider, replace(asking("two"), model="deep", reasoning="medium"))
    await collect(provider, replace(asking("three"), model="deep", effort="thorough"))
    [start] = codex.starts()
    assert start["secrets"] == []
    switched_off = {b for a, b in itertools.pairwise(start["started"]) if a == "--disable"}
    assert {"shell_tool", "unified_exec", "apps", "plugins", "browser_use", "computer_use"} <= (
        switched_off
    )
    assert "notify=[]" in start["started"]
    # No script runner, helpers or editor for any model.
    assert all(m["tool_mode"] is None and m["shell_type"] == "disabled" for m in start["models"])
    first, second, third = codex.sent("thread/start")
    assert first["ephemeral"] is True and first["environments"] == []
    assert (first["sandbox"], first["approvalPolicy"]) == ("read-only", "never")
    assert first["serviceTier"] == "default"
    system = codex.sent("thread/inject_items")[0]["items"][0]
    assert (system["role"], system["content"][0]["text"]) == ("developer", "You are Ray.")
    assert first["config"]["mcp_servers"] == {"owners-server": {"enabled": False}}
    # The model and effort of each request, never those in the owner's settings.
    assert [t["model"] for t in (first, second, third)] == ["main", "deep", "deep"]
    assert [t["effort"] for t in codex.sent("turn/start")] == ["low", "medium", "medium"]
    assert not codex.execs()


async def test_a_thread_is_ready_for_the_next_message_with_the_same_tools(codex, provider):
    def opened() -> list[str]:
        return [t["model"] for t in codex.sent("thread/start")]

    await collect(provider, asking("one", tools=True))
    assert await asyncio.to_thread(eventually, lambda: len(opened()) == 2)
    assert text_of(await collect(provider, asking("two", tools=True))) == "You said two"
    first, second = codex.sent("turn/start")
    assert first["threadId"] != second["threadId"]
    assert await asyncio.to_thread(eventually, lambda: len(opened()) == 3)
    # Another model needs its own thread. A call without tools leaves the ready one alone.
    await collect(provider, asking("three"))
    assert text_of(await collect(provider, replace(asking("x", tools=True), model="deep"))) == (
        "You said x"
    )
    assert opened()[:5] == ["main", "main", "main", "main", "deep"]
    assert not codex.sent("turn/start")[2]["threadId"] == second["threadId"]


async def test_what_was_said_before_goes_in_as_a_conversation(codex, provider):
    request = CompletionRequest(
        messages=[
            LLMMessage("user", "Q"),
            LLMMessage("assistant", "A"),
            LLMMessage("user", "last"),
        ]
    )
    assert text_of(await collect(provider, request)) == "You said last"
    [given] = codex.sent("thread/inject_items")
    assert [(i["role"], i["content"][0]["type"]) for i in given["items"]] == [
        ("user", "input_text"),
        ("assistant", "output_text"),
    ]


async def test_a_tool_and_its_result_are_one_turn(codex, provider):
    asked = asking("tool", tools=True)
    first = await collect(provider, asked)
    # The remark made before using it is not part of the answer.
    assert text_of(first) == ""
    assert calls_of(first) == [ToolCall("tasks.list", {"status": "open"})]
    assert first[-1].is_final and any(c.usage for c in first)
    again = replace(asked, messages=[*asked.messages, LLMMessage("user", "two tasks")])
    assert text_of(await collect(provider, again)) == "Found two tasks"
    assert len(codex.sent("turn/start")) == 1
    assert [t["name"] for t in codex.sent("thread/start")[0]["dynamicTools"]] == [
        "tasks_list",
        "plans_save",
    ]


@pytest.mark.parametrize("text", ["two tools", "late tool"])
async def test_every_call_gets_its_own_result(codex, provider, text):
    request = asking(text, tools=True)
    seen: list[str] = []
    for _ in range(3):
        chunks = await collect(provider, request)
        calls = calls_of(chunks)
        if not calls:
            break
        seen += [call.name for call in calls]
        results = [LLMMessage("user", f"<{call.name}>") for call in calls]
        request = replace(request, messages=[*request.messages, *results])
    assert seen == ["tasks.list", "plans.save"]
    assert text_of(chunks) == "Found <tasks.list> <plans.save>"
    assert len(codex.sent("turn/start")) == 1


async def test_a_turn_ends_when_nobody_brings_the_result(codex, provider):
    """For example because the tool waits for the owner's approval."""
    chunks = await asyncio.create_task(collect(provider, asking("tool", tools=True)))
    assert calls_of(chunks)
    assert await asyncio.to_thread(eventually, lambda: codex.sent("turn/interrupt"))
    assert not provider.server._turns and not provider.server._waiting


async def test_a_result_never_goes_to_someone_elses_turn(codex, provider):
    asked = asking("tool", tools=True)
    await collect(provider, asked)
    again = replace(asked, messages=[*asked.messages, LLMMessage("user", "mine")])
    # The same words from another task, or with other tools, are another conversation.
    other = await asyncio.create_task(collect(provider, again))
    assert text_of(other) == "You said mine"
    assert text_of(await collect(provider, replace(again, tools=()))) == "You said mine"
    assert text_of(await collect(provider, again)) == "Found mine"


async def test_requests_at_the_same_time_do_not_mix(codex, provider):
    answers = await asyncio.gather(
        *(collect(provider, asking(f"number {n} of many words")) for n in range(8))
    )
    assert [text_of(a) for a in answers] == [f"You said number {n} of many words" for n in range(8)]
    assert len(codex.starts()) == 1


async def test_stopping_the_answer_stops_the_turn(codex, provider):
    async def read() -> None:
        async for _ in provider.stream(asking("endless")):
            begun.set()

    begun = asyncio.Event()
    task = asyncio.create_task(read())
    await asyncio.wait_for(begun.wait(), 10)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert await asyncio.to_thread(eventually, lambda: codex.sent("turn/interrupt"))
    # The process stays for the next one.
    assert text_of(await collect(provider, asking("next"))) == "You said next"
    assert len(codex.starts()) == 1


async def test_a_turn_that_takes_too_long_is_stopped(codex):
    provider = CodexCLIProvider(binary=str(codex.path), timeout_seconds=1.5)
    with pytest.raises(ProviderUnavailableError, match="no answer within"):
        await collect(provider, asking("silent"))
    assert await asyncio.to_thread(eventually, lambda: codex.sent("turn/interrupt"))
    assert not codex.execs()
    await provider.aclose()


async def test_codex_is_never_allowed_what_it_asks_for(codex, provider):
    assert text_of(await collect(provider, asking("forbidden", tools=True))) == (
        "Got refused refused refused"
    )


async def test_faults_are_told_apart_without_their_own_words(codex, provider):
    with pytest.raises(RateLimitedError, match="allowance") as spent:
        await collect(provider, asking("spent"))
    assert spent.value.provider == "codex_cli"
    with pytest.raises(ProviderUnavailableError) as broken:
        await collect(provider, asking("broken"))
    assert "private" not in str(spent.value) + str(broken.value)
    with pytest.raises(ProviderUnavailableError, match="in the middle"):
        await collect(provider, asking("cut off"))
    assert text_of(await collect(provider, asking("hiccup"))) == "Back again"
    assert text_of(await collect(provider, asking("only a remark"))) == "Just this"
    assert not codex.execs()


async def test_signed_out_is_said_at_once_and_a_new_sign_in_is_seen(codex, provider):
    codex.mode("signed out")
    started = time.monotonic()
    with pytest.raises(NotSetUpError, match="codex login"):
        await collect(provider, asking("signed out"))
    assert time.monotonic() - started < 10
    codex.mode("")
    assert text_of(await collect(provider, asking("hi"))) == "You said hi"
    assert len(codex.starts()) == 2


@pytest.mark.parametrize("mode", ["old", "broken", "loose"])
async def test_exec_answers_when_the_server_cannot(tmp_path, mode):
    codex = FakeCodex(tmp_path, mode)
    provider = CodexCLIProvider(binary=str(codex.path), timeout_seconds=15)
    assert text_of(await collect(provider, asking("hi", tools=True))) == "From exec"
    [ran] = codex.execs()
    assert "--ephemeral" in ran["exec"] and "tasks.list" in ran["prompt"]
    await provider.aclose()


async def test_a_server_that_dies_is_replaced(codex, provider):
    # Nothing shown yet, so the question is answered the other way.
    assert text_of(await collect(provider, asking("die"))) == "From exec"
    # Part of an answer is on the screen, so it is not started over.
    with pytest.raises(ProviderUnavailableError, match="before it finished"):
        await collect(provider, asking("die later"))
    assert text_of(await collect(provider, asking("hi"))) == "You said hi"
    assert len(codex.starts()) == 3 and len(codex.execs()) == 1


async def test_project_work_still_uses_exec(codex, provider, tmp_path):
    request = replace(asking("hi"), workspace=tmp_path)
    assert text_of(await collect(provider, request)) == "From exec"
    assert not codex.starts()


async def test_it_closes_when_idle_and_with_ray(codex, provider):
    provider.server.idle_seconds = 0.2
    await collect(provider, asking("hi"))
    [first] = codex.starts()
    assert await asyncio.to_thread(eventually, lambda: not Path(first["cwd"]).exists())
    assert not alive(first["pid"])
    provider.server.idle_seconds = 600
    await collect(provider, asking("hi"))
    second = codex.starts()[1]
    assert alive(second["pid"])
    await provider.aclose()
    assert not alive(second["pid"])


async def test_a_ray_agent_runs_the_tool_between_the_two_halves(codex, session, user_id):
    provider = CodexCLIProvider(binary=str(codex.path), timeout_seconds=15)
    registry = ProviderRegistry(
        Settings(_env_file=None, llm_provider="codex_cli", llm_fallback_provider=None)
    )
    registry.register("codex_cli", provider)
    ctx = AgentContext(
        user_id=user_id,
        user_name="Test",
        message="tool",
        history=[],
        tools=AgentToolbox(get_manager(), ToolContext(session=session, user_id=user_id)),
    )
    events = [event async for event in PlanningAgent(registry).run(ctx)]
    [ran] = ctx.tools.results
    assert ran.tool == "tasks.list"
    final = next(event for event in events if isinstance(event, AgentFinished))
    assert final.content.startswith("Found")
    assert len(codex.sent("turn/start")) == 1
    await registry.aclose()
