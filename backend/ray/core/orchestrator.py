"""Ray Core: the pipeline every turn flows through.

It is an async generator rather than a function returning an answer, for two
reasons. Streaming has to be native — bolting it on later would mean buffering the
whole response first. And the trace has to be *recorded* as each step happens, not
reconstructed afterwards or, worse, asked of the model, which would produce a
plausible fiction instead of a fact.
"""

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Any, cast

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from ray.agents.base import AgentContext, AgentFinished, AgentToken
from ray.agents.coding import CodingAgent
from ray.agents.content import ContentAgent
from ray.agents.executive import ExecutiveAgent
from ray.agents.finance import FinanceAgent
from ray.agents.fitness import FitnessAgent
from ray.agents.learning import LearningAgent
from ray.agents.planning import PlanningAgent
from ray.agents.research import ResearchAgent
from ray.agents.router import ExecutiveRouter, RoutingDecision
from ray.config import Settings, get_settings
from ray.core import addressing, plan_turn, plans, routing, situation
from ray.core.contracts import RayRequest, TraceEvent, TraceStage
from ray.core.events import (
    ApprovalEvent,
    DoneEvent,
    ErrorEvent,
    ProviderEvent,
    StreamEvent,
    TokenEvent,
    ToolStreamEvent,
    TraceStreamEvent,
)
from ray.db.session import get_sessionmaker
from ray.domain.enums import MessageRole, Modality
from ray.llm.base import LLMError, ProviderUnavailableError
from ray.llm.catalog import BY_NAME, ProviderEntry, label_for
from ray.llm.registry import (
    Activity,
    Degradation,
    ProviderRegistry,
    get_registry,
    pinned_to,
    watching,
)
from ray.memory.extraction import MemoryExtractor
from ray.memory.retrieval import Retriever, get_retriever
from ray.memory.writer import MemoryWriter
from ray.schemas import WorkspaceRead
from ray.services import (
    activity_service,
    agent_service,
    conversation_service,
    job_service,
    knowledge_service,
    policy_service,
    provider_service,
    space_service,
)
from ray.services.errors import ServiceError
from ray.tools.manager import AgentToolbox, ToolContext, ToolManager, get_manager

log = structlog.get_logger()

_BACKGROUND: set[asyncio.Task[None]] = set()


_COMPARE = (
    "Those are answers from the AI providers that were asked. Report them back: lead with "
    "what they agree on, then say who differs and how, by name. Correct nothing silently, "
    "and if one failed to answer, say so."
)


def _provider_event(activity: Activity) -> ProviderEvent:
    return ProviderEvent(
        provider=activity.provider,
        label=label_for(activity.provider),
        status=activity.status,
        purpose=activity.purpose,
        detail=activity.detail,
    )


def _address(request: RayRequest) -> addressing.Address:
    spoken = request.input_modality is Modality.VOICE
    return addressing.read(addressing.heard(request.message) if spoken else request.message)


def _withheld(asked: tuple[ProviderEntry, ...]) -> tuple[str, ...]:
    """Someone asked for by name may not pass the question on to someone else."""
    if len(asked) != 1:
        return ()
    return ("providers.ask", "web.", "news.") if asked[0].searches else ("providers.ask",)


def _briefing(ctx: AgentContext) -> str:
    """What a provider needs when it cannot see the conversation. ``providers.ask`` adds the
    conversation, its plan and what earlier work found."""
    parts = [
        f"{ctx.user_name} put this to several AI assistants at once, and you are one of them. "
        "Give your own answer only. The others are being asked separately.\n\n"
        f"{ctx.message}"
    ]
    if ctx.notes:
        parts.append(f"Possibly relevant notes:\n{ctx.notes}")
    return "\n\n".join(parts)


def _unmentioned_failures(answers: list[dict[str, Any]], content: str) -> str:
    """Who was asked and gave nothing, if the summary left them out."""
    return " ".join(
        f"{answer['provider']} did not answer: {answer['error']}."
        for answer in answers
        if not answer["ok"] and answer["provider"].lower() not in content.lower()
    )


def _local_time() -> str:
    now = datetime.now().astimezone()
    return f"{now:%A}, {now.day} {now:%B %Y, %H:%M %Z}"


def _agent_instance(
    name: str, providers: ProviderRegistry, on_degrade: Callable[[Degradation], None]
) -> Any:
    constructors: dict[str, type] = {
        "executive": ExecutiveAgent,
        "planning": PlanningAgent,
        "coding": CodingAgent,
        "learning": LearningAgent,
        "research": ResearchAgent,
        "fitness": FitnessAgent,
        "content": ContentAgent,
        "finance": FinanceAgent,
    }
    return constructors[name](providers, on_degrade=on_degrade)


class Orchestrator:
    def __init__(
        self,
        *,
        providers: ProviderRegistry | None = None,
        retriever: Retriever | None = None,
        writer: MemoryWriter | None = None,
        settings: Settings | None = None,
        tool_manager: ToolManager | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._providers = providers or get_registry()
        self._retriever = retriever or get_retriever(self._settings)
        self._writer = writer or MemoryWriter(
            MemoryExtractor(self._providers), settings=self._settings
        )
        self._tool_manager = tool_manager or get_manager()
        self._router = ExecutiveRouter(self._providers)

    async def run(
        self, session: AsyncSession, request: RayRequest, user_name: str
    ) -> AsyncIterator[StreamEvent]:
        """Run one turn, yielding what happens as it happens.

        The pipeline runs as its own task and reports through a queue. That is what
        lets a provider's start or a tool's progress reach the screen while the
        pipeline is still waiting on it. Abandoning this generator stops the task,
        and with it any provider process.
        """
        queue: asyncio.Queue[StreamEvent | None] = asyncio.Queue()

        async def pipeline() -> None:
            try:
                with watching(lambda activity: queue.put_nowait(_provider_event(activity))):
                    async for event in self._pipeline(session, request, user_name, queue):
                        queue.put_nowait(event)
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(pipeline())
        try:
            while (event := await queue.get()) is not None:
                yield event
            await task
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def _pipeline(
        self,
        session: AsyncSession,
        request: RayRequest,
        user_name: str,
        queue: "asyncio.Queue[StreamEvent | None]",
    ) -> AsyncIterator[StreamEvent]:
        started = time.perf_counter()
        trace: list[TraceEvent] = []

        def record(stage: TraceStage, **detail: object) -> TraceStreamEvent:
            trace.append(TraceEvent(stage=stage, detail=detail))
            return TraceStreamEvent(stage=stage, detail=detail)

        conversation = await conversation_service.get_or_create(
            session, request.user_id, request.conversation_id, first_message=request.message
        )
        await conversation_service.add_message(
            session,
            conversation.id,
            role=MessageRole.USER,
            content=request.message,
            input_modality=request.input_modality,
        )
        await session.commit()

        history = await conversation_service.history_for_model(
            session, conversation.id, window=self._settings.history_window
        )
        history = history[:-1]

        memories = await self._retriever.retrieve(
            session, request.user_id, request.message, project_id=request.project_id
        )
        await session.commit()
        yield record(
            "memory",
            conversation_id=str(conversation.id),
            count=len(memories),
            top_score=round(max((m.score for m in memories), default=0.0), 3),
            categories=sorted({m.category for m in memories}),
        )

        space = await self._workspace(session, request, conversation.id)
        address = _address(request)
        intent = routing.intent_of(request.message)
        decision = routing.decide(
            intent=intent,
            policy=await policy_service.read(session, request.user_id),
            address=address,
            selected=request.provider or "",
            workspace=space,
            fallback=self._settings.llm_provider,
        )
        # Someone named in the sentence wins over the choice in the interface, which stays
        # on between requests.
        asked = tuple(named.entry for named in address.named)
        if not asked and decision.pinned:
            asked = (BY_NAME[decision.provider],)

        folders = tuple(space.note_folders) if space else ()
        if routing.recalls(request.message) and not folders:
            notes = await knowledge_service.recalled(
                session, request.user_id, request.message, self._settings
            )
        else:
            notes = await knowledge_service.relevant(
                session,
                request.user_id,
                request.message,
                self._settings,
                folders=folders,
                deep=intent in ("plan", "design") or bool(folders),
            )
        decision.context = list(notes.sources)
        if notes.sources:
            # Named, never quoted: the trace says which notes left the vault.
            yield record("notes", sources=list(notes.sources), characters=len(notes.text))

        agents_enabled = {
            a.name for a in await agent_service.list_agents(session, request.user_id) if a.enabled
        }
        here = job_service.Here(conversation.id, space.id if space else None)
        command = plan_turn.command(request.message) if not address.named else None
        if command:
            specialists = RoutingDecision(agents=("planning",), mode="explicit", reason=command[0])
        elif asked:
            specialists = RoutingDecision(agents=(), mode="explicit", reason=decision.reason)
        else:
            specialists = await self._router.decide(request.message, enabled=agents_enabled)
        try:
            if not command:
                known = await provider_service.limits_of(session, decision.provider)
                decision = await routing.settle(decision, known, self._providers)
        except LLMError as exc:
            yield ErrorEvent(message=f"{label_for(exc.provider)} {exc}.", retryable=False)
            return
        yield record(
            "routing",
            agents=list(specialists.agents),
            mode=specialists.mode,
            fan_out=specialists.fan_out,
            reason=specialists.reason,
            route=decision.model_dump(mode="json"),
        )

        tool_ctx = ToolContext(
            session=session,
            user_id=request.user_id,
            conversation_id=conversation.id,
            project_id=request.project_id,
            workspace_id=space.id if space else None,
            request=request.message,
        )
        toolbox = AgentToolbox(
            self._tool_manager,
            tool_ctx,
            on_status=lambda tool, status: queue.put_nowait(ToolStreamEvent(tool, status)),
        )
        asked_text = request.message
        if address.named and plans.review_requested(asked_text):
            # Someone named answers directly, so the saved plan goes with the question.
            with contextlib.suppress(ServiceError):
                asked_text = await plans.review_prompt(
                    session, request.user_id, asked_text, here=here
                )
        ctx = AgentContext(
            user_id=request.user_id,
            user_name=user_name,
            message=asked_text,
            history=history,
            memories=memories,
            tools=toolbox,
            output_modality=request.output_modality,
            project_id=request.project_id,
            notes=notes.text,
            providers=await provider_service.brief(session),
            answering_as=asked[0].label if len(asked) == 1 else "",
            workspace=await space_service.briefing(session, space) if space else "",
            situation=await situation.facts(session, request.user_id, here, first_turn=not history),
            withheld=_withheld(asked),
            now=_local_time(),
        )

        agent_name = "executive"
        answer = plan_turn.Answer(request.message, toolbox.results)
        degradations: list[Degradation] = []
        agent: Any = None

        try:
            if command:
                tool, arguments = command
                await toolbox.call(tool, arguments, allowed=(tool,))
                agent_name = "planning"
            elif len(asked) > 1:
                # Asked of several: they answer at the same time, then Ray reports back.
                agent = ExecutiveAgent(
                    self._providers,
                    temperature=self._settings.llm_temperature,
                    on_degrade=degradations.append,
                )
                result = await toolbox.call(
                    "providers.ask",
                    {"providers": [entry.name for entry in asked], "task": _briefing(ctx)},
                    allowed=("providers.ask",),
                )
                answers = cast(list[dict[str, Any]], result.data.get("results", []))
                if not any(answer["ok"] for answer in answers):
                    reasons = "; ".join(f"{a['provider']}: {a['error']}" for a in answers)
                    raise ProviderUnavailableError(reasons or result.error)
                async for event in answer.stream(
                    agent.compose(
                        ctx,
                        [
                            {
                                "agent": answer["provider"],
                                "content": answer.get("answer")
                                or f"(Failed to answer: {answer['error']})",
                            }
                            for answer in answers
                        ],
                        instruction=_COMPARE,
                    )
                ):
                    yield event
                yield record(
                    "agent",
                    agent=agent.name,
                    provider=self._providers.answering_provider,
                    composing=True,
                )
                missing = _unmentioned_failures(answers, answer.content)
                if missing:
                    answer.content += f"\n\n{missing}"
                    answer.speech += f" {missing}"
            elif not specialists.agents:
                if asked and plans.review_requested(request.message):
                    try:
                        ctx.message = await plans.review_prompt(
                            session, request.user_id, request.message, here=here
                        )
                    except ServiceError as exc:
                        yield ErrorEvent(message=str(exc))
                        return
                agent = ExecutiveAgent(
                    self._providers,
                    temperature=self._settings.llm_temperature,
                    on_degrade=degradations.append,
                )
                with routing.following(decision):
                    async for event in answer.stream(agent.run(ctx)):
                        yield event
                yield record("agent", agent=agent.name, provider=self._providers.answering_provider)
                agent_name = agent.name
            elif not specialists.fan_out:
                agent = _agent_instance(specialists.agents[0], self._providers, degradations.append)
                with routing.following(decision):
                    async for event in answer.stream(agent.run(ctx)):
                        yield event
                yield record("agent", agent=agent.name, provider=self._providers.answering_provider)
                agent_name = agent.name
            else:
                # Fan-out: specialists run without streaming, then Executive composes.
                outputs: list[dict[str, str]] = []
                for name in specialists.agents:
                    agent = _agent_instance(name, self._providers, degradations.append)
                    text = await self._run_agent_silent(
                        agent,
                        ctx,
                    )
                    yield record(
                        "agent", agent=agent.name, provider=self._providers.answering_provider
                    )
                    outputs.append({"agent": agent.name, "content": text})

                exec_agent = ExecutiveAgent(
                    self._providers,
                    temperature=self._settings.llm_temperature,
                    on_degrade=degradations.append,
                )
                async for event in answer.stream(exec_agent.compose(ctx, outputs)):
                    yield event
                yield record(
                    "agent",
                    agent="executive",
                    provider=self._providers.answering_provider,
                    composing=True,
                )
                agent_name = "executive"

        except LLMError as exc:
            log.warning("orchestrator.provider_failed", error=str(exc), provider=exc.provider)
            # A provider can fail while summarising a committed save. Deliver the
            # receipt (or the tool error) even when it cannot finish the prose.
            if not any(r.tool in ("plans.save", "plans.revise") for r in toolbox.results):
                await self._finish_activity(
                    session, request, conversation.id, agent_name, started, success=False
                )
                yield ErrorEvent(
                    message=f"{label_for(exc.provider)} could not answer: {exc}"
                    if exc.provider
                    else str(exc),
                    retryable=exc.is_retryable,
                )
                return

        for failed, reason in dict.fromkeys((d.failed_provider, d.reason) for d in degradations):
            yield record(
                "provider",
                failed=failed,
                reason=reason,
                answered_by=self._providers.answering_provider,
            )

        if remaining := answer.finish():
            yield TokenEvent(text=remaining)
        content, speech_text = answer.content, answer.speech
        if toolbox.results:
            cards = {
                str(r.data["plan"]): r.data
                for r in toolbox.results
                if r.ok and r.tool.startswith("plans.") and r.data.get("link")
            }
            yield record(
                "tool",
                **({"plans": list(cards.values())} if cards else {}),
                tools=[r.tool for r in toolbox.results],
                statuses=[r.status for r in toolbox.results],
                pending=[str(r.invocation_id) for r in toolbox.results if r.invocation_id],
            )
            for result in toolbox.results:
                if result.status == "pending_approval" and result.invocation_id:
                    yield ApprovalEvent(
                        invocation_id=result.invocation_id,
                        tool=result.tool,
                        payload=cast(dict[str, object], result.data.get("payload", {})),
                    )

        duration_ms = int((time.perf_counter() - started) * 1000)
        yield record("compose", duration_ms=duration_ms, spoken_chars=len(speech_text))

        message = await conversation_service.add_message(
            session,
            conversation.id,
            role=MessageRole.ASSISTANT,
            content=content,
            speech_text=speech_text,
            agent_name=agent_name,
            trace={"events": [{"stage": e.stage, **e.detail} for e in trace]},
        )
        await self._finish_activity(
            session, request, conversation.id, agent_name, started, success=True
        )
        self._learn(
            request,
            user_message=request.message,
            assistant_message=content,
            source_message_id=message.id,
        )

        yield DoneEvent(
            conversation_id=conversation.id,
            message_id=message.id,
            agent_name=agent_name,
            speech_text=speech_text,
            duration_ms=duration_ms,
        )

    async def _workspace(
        self, session: AsyncSession, request: RayRequest, conversation_id: uuid.UUID
    ) -> WorkspaceRead | None:
        """Where this turn belongs: as said, as picked, or where the conversation already is."""
        spaces = await space_service.listed(session, request.user_id)
        chosen = space_service.spoken_of(request.message, spaces) or next(
            (space for space in spaces if space.id == request.workspace_id), None
        )
        if chosen is None:
            return await space_service.of_conversation(session, request.user_id, conversation_id)
        await space_service.move(session, request.user_id, conversation_id, chosen)
        await session.commit()
        return chosen

    async def _run_agent_silent(self, agent: Any, ctx: AgentContext) -> str:
        content = ""
        async for event in agent.run(ctx):
            if isinstance(event, AgentToken):
                content += event.text
            elif isinstance(event, AgentFinished):
                content = event.content
        return content

    def _learn(
        self,
        request: RayRequest,
        *,
        user_message: str,
        assistant_message: str,
        source_message_id: uuid.UUID,
    ) -> None:
        if not self._settings.memory_enabled or not assistant_message.strip():
            return

        async def learn() -> None:
            # This outlives the turn, so it must not report to the turn's stream or
            # inherit the provider the person picked for it.
            with watching(None), pinned_to(None):
                await remember()

        async def remember() -> None:
            async with get_sessionmaker()() as learn_session:
                await self._writer.write_exchange(
                    learn_session,
                    request.user_id,
                    user_message=user_message,
                    assistant_message=assistant_message,
                    source_message_id=source_message_id,
                    project_id=request.project_id,
                )

        task = asyncio.create_task(learn())
        _BACKGROUND.add(task)
        task.add_done_callback(_BACKGROUND.discard)

    async def _finish_activity(
        self,
        session: AsyncSession,
        request: RayRequest,
        conversation_id: uuid.UUID,
        agent_name: str,
        started: float,
        *,
        success: bool,
    ) -> None:
        await activity_service.record_activity(
            session,
            user_id=request.user_id,
            conversation_id=conversation_id,
            agent_name=agent_name,
            action="respond",
            summary=request.message,
            duration_ms=int((time.perf_counter() - started) * 1000),
            success=success,
        )
        await session.commit()
