"""The pipeline, against a scripted provider (no network)."""

import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ray.agents.executive import to_speech
from ray.config import Settings
from ray.core.contracts import RayRequest
from ray.core.events import (
    DoneEvent,
    ErrorEvent,
    ProviderEvent,
    StreamEvent,
    TokenEvent,
    ToolStreamEvent,
    TraceStreamEvent,
)
from ray.core.orchestrator import Orchestrator
from ray.db.models import AgentActivity, Message
from ray.domain.enums import MessageRole, Modality
from ray.llm.base import Chunk, ProviderUnavailableError, RateLimitedError
from ray.llm.registry import ProviderRegistry
from ray.services import conversation_service
from tests.fakes import FakeProvider


def _registry(provider: FakeProvider) -> ProviderRegistry:
    registry = ProviderRegistry(Settings(llm_provider="mock", llm_fallback_provider=None))
    registry.register("mock", provider)
    return registry


def _orchestrator(provider: FakeProvider, **settings: object) -> Orchestrator:
    return Orchestrator(
        providers=_registry(provider),
        settings=Settings(llm_provider="mock", llm_fallback_provider=None, **settings),  # type: ignore[arg-type]
    )


async def _collect(
    orchestrator: Orchestrator, session: AsyncSession, request: RayRequest
) -> list[StreamEvent]:
    return [event async for event in orchestrator.run(session, request, "Rayan")]


def _request(user_id: uuid.UUID, message: str = "hello", **kwargs: object) -> RayRequest:
    return RayRequest(user_id=user_id, message=message, **kwargs)  # type: ignore[arg-type]


async def test_events_arrive_in_pipeline_order(session: AsyncSession, user_id: uuid.UUID) -> None:
    events = await _collect(
        _orchestrator(FakeProvider(["Hi ", "there"])), session, _request(user_id)
    )

    stages = [e.stage for e in events if isinstance(e, TraceStreamEvent)]
    assert stages[:3] == ["memory", "routing", "agent"]
    assert "".join(e.text for e in events if isinstance(e, TokenEvent)) == "Hi there"
    assert isinstance(events[-1], DoneEvent)


async def test_fallback_trace_attributes_the_answer_not_the_preferred_provider(session, user_id):
    registry = ProviderRegistry(Settings(llm_provider="gemini", llm_fallback_provider="ollama"))
    registry.register(
        "gemini",
        FakeProvider(name="gemini", fail_with=RateLimitedError("quota", provider="gemini")),
    )
    registry.register("ollama", FakeProvider(name="ollama", chunks=["real"]))
    events = await _collect(Orchestrator(providers=registry), session, _request(user_id))
    agents = [e for e in events if isinstance(e, TraceStreamEvent) and e.stage == "agent"]
    assert agents and all(e.detail["provider"] == "ollama" for e in agents)
    done = events[-1]
    assert isinstance(done, DoneEvent)
    saved = await session.get(Message, done.message_id)
    assert all(e["provider"] == "ollama" for e in saved.trace["events"] if e["stage"] == "agent")


async def test_a_fallback_is_announced_as_it_happens_and_kept_in_the_trace(session, user_id):
    registry = ProviderRegistry(Settings(llm_provider="gemini", llm_fallback_provider="ollama"))
    failure = RateLimitedError("quota", provider="gemini")
    registry.register("gemini", FakeProvider(name="gemini", fail_with=failure))
    registry.register("ollama", FakeProvider(["real"], name="ollama"))

    events = await _collect(Orchestrator(providers=registry), session, _request(user_id))

    seen = [(e.provider, e.status) for e in events if isinstance(e, ProviderEvent)]
    assert seen == [
        ("gemini", "started"),
        ("gemini", "failed"),
        ("ollama", "started"),
        ("ollama", "answering"),
        ("ollama", "finished"),
    ]
    trace = [e.detail for e in events if isinstance(e, TraceStreamEvent) and e.stage == "provider"]
    assert trace == [{"failed": "gemini", "reason": "quota", "answered_by": "ollama"}]


@pytest.mark.parametrize("chosen", ["in the sentence", "in the interface"])
async def test_a_provider_asked_for_by_name_is_never_replaced(session, user_id, chosen):
    registry = ProviderRegistry(Settings(llm_provider="gemini", llm_fallback_provider="ollama"))
    standby = FakeProvider(name="ollama")
    registry.register("gemini", FakeProvider(name="gemini"))
    registry.register("ollama", standby)
    failure = ProviderUnavailableError("down", provider="grok_cli")
    registry.register("grok_cli", FakeProvider(name="grok_cli", fail_with=failure))
    request = (
        _request(user_id, "Ask Grok what happened today")
        if chosen == "in the sentence"
        else _request(user_id, "what happened today", provider="grok_cli")
    )

    events = await _collect(Orchestrator(providers=registry), session, request)

    assert isinstance(events[-1], ErrorEvent)
    assert events[-1].message == "Grok could not answer: down"
    assert standby.calls == []


async def test_the_chosen_provider_answers_itself_and_cannot_pass_it_on(session, user_id):
    registry = ProviderRegistry(Settings(llm_provider="gemini", llm_fallback_provider="ollama"))
    grok = FakeProvider(["From Grok"], name="grok_cli")
    registry.register("grok_cli", grok)

    events = await _collect(
        Orchestrator(providers=registry), session, _request(user_id, "Grok, what is new?")
    )

    assert "".join(e.text for e in events if isinstance(e, TokenEvent)) == "From Grok"
    offered = {tool.name for tool in grok.calls[0].tools}
    assert "tasks.list" in offered
    assert not offered & {"providers.ask", "web.search", "news.headlines"}


async def test_several_providers_are_asked_and_a_failure_among_them_is_reported(
    session, user_id, monkeypatch
):
    registry = ProviderRegistry(Settings(llm_provider="gemini", llm_fallback_provider=None))
    composer = FakeProvider(["Together"], name="gemini")
    failure = ProviderUnavailableError("down", provider="grok_cli")
    registry.register("gemini", composer)
    registry.register("claude_cli", FakeProvider(["Claude says yes"], name="claude_cli"))
    registry.register("grok_cli", FakeProvider(name="grok_cli", fail_with=failure))
    monkeypatch.setattr("ray.tools.provider_tools.get_registry", lambda: registry)

    events = await _collect(
        Orchestrator(providers=registry), session, _request(user_id, "Ask Claude and Grok: yes?")
    )

    assert isinstance(events[-1], DoneEvent)
    notes = composer.calls[0].messages[-2].content
    assert "Claude says yes" in notes
    assert "Grok" in notes and "Failed to answer: down" in notes
    # The summary left Grok out, so Ray says it.
    assert events[-1].speech_text == "Together Grok did not answer: down."


async def test_a_tool_asked_for_again_with_the_same_arguments_runs_once(session, user_id):
    model = FakeProvider(["Done"], name="mock", tool_routing={"date.today": {}})
    events = await _collect(_orchestrator(model), session, _request(user_id, "Is it a weekend?"))

    ran = [e for e in events if isinstance(e, ToolStreamEvent) and e.status == "running"]
    assert len(model.calls) > 2 and len(ran) == 1
    assert "already have the result" in model.calls[-1].messages[-1].content


async def test_abandoning_a_turn_stops_the_provider(session, user_id):
    stopped = asyncio.Event()

    class Endless(FakeProvider):
        async def stream(self, request):
            try:
                yield Chunk(text="one")
                await asyncio.sleep(60)
            finally:
                stopped.set()

    turn = _orchestrator(Endless(name="mock")).run(session, _request(user_id), "Rayan")
    async for event in turn:
        if isinstance(event, TokenEvent):
            break
    await turn.aclose()
    await asyncio.wait_for(stopped.wait(), 1)


async def test_a_question_that_was_stopped_is_not_answered_with_the_next_one(session, user_id):
    async def ask(model: FakeProvider, message: str, conversation_id=None):
        request = _request(user_id, message, conversation_id=conversation_id)
        return (await _collect(_orchestrator(model), session, request))[-1]

    first = await ask(FakeProvider(["Hi"], name="mock"), "Hello there")
    down = ProviderUnavailableError("x", provider="mock")
    await ask(FakeProvider(name="mock", fail_with=down), "What is a bill?", first.conversation_id)
    model = FakeProvider(["4"], name="mock")
    await ask(model, "What is 2+2?", first.conversation_id)

    sent = model.calls[-1].messages
    assert [m.role for m in sent] == ["user", "assistant", "user", "assistant", "user"]
    assert sent[3].content == conversation_service.UNANSWERED


async def test_user_message_is_persisted_before_the_model_is_called(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    """A provider that dies must not take the user's words with it."""
    provider = FakeProvider(fail_with=ProviderUnavailableError("down", provider="mock"))
    events = await _collect(_orchestrator(provider), session, _request(user_id, "remember this"))

    assert isinstance(events[-1], ErrorEvent)
    stored = list((await session.execute(select(Message))).scalars())
    assert [m.content for m in stored] == ["remember this"]
    assert stored[0].role is MessageRole.USER


async def test_answer_is_persisted_with_trace_and_speech(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    events = await _collect(_orchestrator(FakeProvider(["Done."])), session, _request(user_id))
    done = events[-1]
    assert isinstance(done, DoneEvent)

    message = await session.get(Message, done.message_id)
    assert message is not None
    assert message.content == "Done."
    assert message.speech_text == "Done."
    assert message.agent_name == "executive"
    # The trace is recorded by the code that did the work, not narrated by the model.
    assert message.trace is not None
    assert [e["stage"] for e in message.trace["events"]][:3] == ["memory", "routing", "agent"]


async def test_conversation_continues_and_history_is_passed_to_the_model(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    provider = FakeProvider(["ok"])
    orchestrator = _orchestrator(provider)

    first = await _collect(orchestrator, session, _request(user_id, "one"))
    done = first[-1]
    assert isinstance(done, DoneEvent)
    await _collect(
        orchestrator, session, _request(user_id, "two", conversation_id=done.conversation_id)
    )

    # Second call sees turn one, and the current turn is not duplicated.
    second_request = provider.calls[-1]
    assert [m.content for m in second_request.messages] == ["one", "ok", "two"]


async def test_history_window_is_respected(session: AsyncSession, user_id: uuid.UUID) -> None:
    provider = FakeProvider(["ok"])
    orchestrator = _orchestrator(provider, history_window=2)

    conversation_id: uuid.UUID | None = None
    for index in range(3):
        events = await _collect(
            orchestrator, session, _request(user_id, f"m{index}", conversation_id=conversation_id)
        )
        done = events[-1]
        assert isinstance(done, DoneEvent)
        conversation_id = done.conversation_id

    assert len(provider.calls[-1].messages) <= 2


async def test_unknown_conversation_id_starts_a_new_one_instead_of_failing(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    events = await _collect(
        _orchestrator(FakeProvider()),
        session,
        _request(user_id, "hi", conversation_id=uuid.uuid4()),
    )
    assert isinstance(events[-1], DoneEvent)


async def test_voice_output_changes_the_prompt(session: AsyncSession, user_id: uuid.UUID) -> None:
    provider = FakeProvider(["ok"])
    await _collect(
        _orchestrator(provider),
        session,
        _request(user_id, "hi", output_modality=Modality.VOICE),
    )
    assert "spoken aloud" in provider.calls[-1].system


async def test_activity_is_logged_for_success_and_failure(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    await _collect(_orchestrator(FakeProvider(["ok"])), session, _request(user_id))
    await _collect(
        _orchestrator(FakeProvider(fail_with=RateLimitedError("quota", provider="mock"))),
        session,
        _request(user_id),
    )
    rows = list((await session.execute(select(AgentActivity))).scalars())
    assert sorted(row.success for row in rows) == [False, True]


async def test_error_event_marks_a_rate_limit_as_retryable(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    events = await _collect(
        _orchestrator(FakeProvider(fail_with=RateLimitedError("quota", provider="mock"))),
        session,
        _request(user_id),
    )
    error = events[-1]
    assert isinstance(error, ErrorEvent)
    assert error.retryable is True
    assert "quota" in error.message


class TestSpeechRendering:
    """``speech_text`` is what gets read aloud, so markdown must not survive."""

    def test_code_blocks_become_a_pointer_to_the_screen(self) -> None:
        spoken = to_speech("Try this:\n```python\nprint(1)\n```\nThat's it.")
        assert "print(1)" not in spoken
        assert "on screen" in spoken

    def test_markdown_markers_are_stripped(self) -> None:
        spoken = to_speech("## Heading\n- **first** item\n- `second`")
        assert "#" not in spoken and "*" not in spoken and "`" not in spoken
        assert "first item" in spoken

    def test_long_answers_are_truncated_at_a_sentence(self) -> None:
        spoken = to_speech(" ".join(["word"] * 200) + ". End.")
        assert len(spoken.split()) < 120
        assert spoken.endswith("The rest is on screen.")
