"""Specialist agent flows: the agent loop calls tools and emits trace events."""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.agents.base import AgentContext, AgentFinished, AgentToken
from ray.agents.executive import ExecutiveAgent
from ray.agents.planning import PlanningAgent
from ray.agents.research import ResearchAgent
from ray.config import get_settings
from ray.domain.enums import Modality
from ray.integrations.knowledge import NotionAdapter
from ray.llm.base import Chunk, CompletionRequest, ToolCall
from ray.llm.registry import ProviderRegistry
from ray.schemas import TaskCreate
from ray.services import integration_service, task_service, tool_service
from ray.tools.manager import AgentToolbox, ToolContext, get_manager
from tests.fakes import FakeProvider


def _settings():
    # Route to the fake test double, never to a real model.
    return get_settings().model_copy(update={"llm_provider": "mock", "llm_fallback_provider": None})


async def _run_agent(agent, ctx: AgentContext) -> tuple[str, list[str]]:
    text = ""
    tool_names: list[str] = []
    async for event in agent.run(ctx):
        if isinstance(event, AgentToken):
            text += event.text
        elif isinstance(event, AgentFinished):
            text = event.content
    for result in ctx.tools.results:
        tool_names.append(result.tool)
    return text, tool_names


async def test_planning_agent_calls_task_list(session: AsyncSession, user_id: uuid.UUID) -> None:
    """A planning request routes to the Planning Agent and reads the user's tasks."""
    provider = FakeProvider(
        ["Done."],
        tool_routing={"tasks.list": {}},
    )
    registry = ProviderRegistry(_settings())
    registry.register("mock", provider)

    manager = get_manager()
    ctx = AgentContext(
        user_id=user_id,
        user_name="Rayan",
        message="Plan my week",
        history=[],
        tools=AgentToolbox(manager, ToolContext(session=session, user_id=user_id)),
        output_modality=Modality.TEXT,
    )
    agent = PlanningAgent(registry)

    text, tools = await _run_agent(agent, ctx)

    assert "tasks.list" in tools
    assert text
    assert provider.calls
    # The first planning decision offered the tool, the second streamed the answer.
    assert any(c.tools for c in provider.calls)


@pytest.mark.parametrize("approve", [True, False])
async def test_research_append_requests_approval_before_writing(
    session: AsyncSession, user_id: uuid.UUID, auth_client: httpx.AsyncClient, monkeypatch, approve
) -> None:
    payload = {"page_id": "test-page", "content": "Ray append test"}
    provider = FakeProvider(tool_routing={"notion.append": payload})
    registry = ProviderRegistry(_settings())
    registry.register("mock", provider)
    requests = []

    def wire(request):
        requests.append(request)
        return httpx.Response(200, json={"results": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(wire)) as client:

        async def resolve(*args, **kwargs):
            return NotionAdapter("test-token", client=client)

        monkeypatch.setattr(integration_service, "resolve_adapter", resolve)
        # Offered only to someone whose Notion is set up.
        assert not get_manager().specs(["notion.append"])
        tools_by_name = get_manager().tools
        connected = replace(tools_by_name["notion.append"], ready=lambda: True)
        monkeypatch.setitem(tools_by_name, "notion.append", connected)
        ctx = AgentContext(
            user_id=user_id,
            user_name="Test User",
            message="Append the line 'Ray append test' to Notion page test-page. "
            "Request approval and wait.",
            tools=AgentToolbox(get_manager(), ToolContext(session=session, user_id=user_id)),
        )
        text, tools = await _run_agent(ResearchAgent(registry), ctx)

        assert tools == ["notion.append"]
        assert "need your approval" in text
        assert not requests
        assert len(provider.calls) == 1
        request = provider.calls[0]
        assert "To request approval for a write, call the write tool" in request.system
        assert 'conversational "yes"' in request.system
        spec = next(tool for tool in request.tools if tool.name == "notion.append")
        assert spec.parameters["required"] == ["page_id", "content"]
        assert "queues a pending approval" in spec.description

        pending = await tool_service.list_pending(session, user_id)
        assert len(pending) == 1
        assert pending[0].payload == payload
        action = "approve" if approve else "reject"
        response = await auth_client.post(
            f"/approvals/{pending[0].id}/{action}", json={"always_allow": False}
        )
        assert response.status_code == 200
        assert response.json()["invocation"]["status"] == ("executed" if approve else "rejected")
        assert len(requests) == int(approve)
        if approve:
            assert requests[0].method == "PATCH"
            assert requests[0].url.path == "/v1/blocks/test-page/children"
            children = json.loads(requests[0].content)["children"]
            assert len(children) == 1
            assert children[0]["paragraph"]["rich_text"][0]["text"]["content"] == payload["content"]
        assert not await tool_service.list_pending(session, user_id)


async def test_an_approval_names_the_task_it_would_change(
    session: AsyncSession, user_id: uuid.UUID, auth_client: httpx.AsyncClient
) -> None:
    task = await task_service.create_task(session, user_id, TaskCreate(title="Buy milk"))
    asked = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id),
        "tasks.update",
        {"task_id": str(task.id), "status": "done"},
        allowed=("tasks.update",),
    )

    assert asked.data["summary"] == "Mark “Buy milk” as done"
    [pending] = (await auth_client.get("/approvals")).json()
    assert pending["names"] == {"task_id": "Buy milk"}

    done = await auth_client.post(f"/approvals/{pending['id']}/approve", json={})
    assert done.status_code == 200
    changed = done.json()["invocation"]["result"]["task"]
    assert (changed["title"], changed["status"]) == ("Buy milk", "done")


class _Scripted(FakeProvider):
    """Makes the given calls in order, then answers."""

    def __init__(self, calls: list[tuple[str, dict[str, object]]], answer: str) -> None:
        super().__init__([answer])
        self._script = list(calls)

    async def stream(self, request: CompletionRequest) -> AsyncIterator[Chunk]:
        if self._script and request.tools:
            self.calls.append(request)
            name, arguments = self._script.pop(0)
            yield Chunk(is_final=True, tool_calls=(ToolCall(name=name, arguments=arguments),))
            return
        async for chunk in super().stream(request):
            yield chunk


async def test_a_brain_dump_goes_on_past_the_first_approval(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    provider = _Scripted(
        [
            ("tasks.create", {"title": "Finish the problem set"}),
            ("tasks.create", {"title": "Email the housing office"}),
            ("tasks.list", {}),
        ],
        "You have nothing else due.",
    )
    registry = ProviderRegistry(_settings())
    registry.register("mock", provider)
    ctx = AgentContext(
        user_id=user_id,
        user_name="Test User",
        message="A few things on my mind. I need to finish the problem set by Tuesday, and I "
        "should email the housing office about the lease. Add both, then tell me what else is due.",
        tools=AgentToolbox(get_manager(), ToolContext(session=session, user_id=user_id)),
    )

    text, tools = await _run_agent(ExecutiveAgent(registry), ctx)

    assert tools == ["tasks.create", "tasks.create", "tasks.list"]
    assert len(await tool_service.list_pending(session, user_id)) == 2
    assert "Finish the problem set" in text and "Email the housing office" in text
    assert text.startswith("You have nothing else due.")
    assert not await task_service.list_tasks(session, user_id)
