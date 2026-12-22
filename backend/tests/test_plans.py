import json
import uuid
from datetime import datetime

import pytest

from ray.core import plans
from ray.core.events import ApprovalEvent, TokenEvent, TraceStreamEvent
from ray.core.orchestrator import Orchestrator
from ray.db.models import Message
from ray.domain.enums import Modality, TaskPriority, TaskStatus
from ray.schemas import TaskUpdate
from ray.services import job_service, task_service
from ray.services.errors import ServiceError
from ray.tools.manager import ToolContext, get_manager
from tests.fakes import FakeProvider
from tests.test_orchestrator import _collect, _orchestrator, _registry, _request

EXAM = {
    "title": "Winter break",
    "constraints": "Start nothing yet",
    "tasks": [
        {
            "key": "cs_exam",
            "title": "Prepare for CS exam",
            "due": "tomorrow",
            "priority": "HIGH",
            "owner": "me",
            "acceptance": None,
        },
        {"title": "Set up Ray", "dependencies": "CS_EXAM", "priority": "medium"},
        "Organize winter projects",
    ],
}


def test_keys_dates_and_dependencies_are_repaired():
    plan = plans.parse(EXAM)
    exam, ray, projects = plan.tasks
    assert exam.key == "cs-exam" and ray.depends_on == ["cs-exam"]
    assert exam.priority == "high" and exam.due.hour == 23 and exam.due.tzinfo
    assert projects.priority == ray.priority == "normal"
    assert plan.constraints == ["Start nothing yet"]
    assert plans.parse(plan.model_dump()) == plan


def test_collisions_are_resolved_without_guessing_dependencies():
    tasks = [
        {"title": "Study", "key": "A_B"},
        {"title": "Play", "key": "a b"},
        {"title": "Sleep", "key": "x" * 40, "depends_on": "a b"},
    ]
    plan = plans.parse({**EXAM, "tasks": tasks})
    assert [t.key for t in plan.tasks] == ["a-b", "a-b-2", "x" * 31]
    assert plan.tasks[-1].depends_on == ["a-b-2"]
    tasks[2]["depends_on"] = "a-b"
    with pytest.raises(ServiceError, match="distinct keys"):
        plans.parse({**EXAM, "tasks": tasks})


async def test_latest_plan_is_scoped_and_keeps_its_id(session, user_id, auth_client):
    ctx = ToolContext(session=session, user_id=user_id)
    invoke = get_manager().invoke
    first = await invoke(ctx, "plans.save", {**EXAM, "title": "Old plan"})
    saved = await invoke(ctx, "plans.save", EXAM)
    key = saved.data["plan"]
    assert saved.data["link"] == f"/planner?plan={key}"
    assert (await invoke(ctx, "plans.approve", {})).data["status"] == "approved"
    assert not await task_service.list_tasks(session, user_id)
    revised = await invoke(ctx, "plans.revise", {"task": "exam", "due": "Tuesday"})
    assert revised.data["plan"] == key and revised.data["version"] == 2
    assert datetime.fromisoformat(revised.data["tasks"][0]["due"]).weekday() == 1
    assert revised.data["tasks"][1:] == saved.data["tasks"][1:]
    assert revised.data["status"] == "draft"
    assert (await invoke(ctx, "plans.show", {})).data == revised.data
    assert (await invoke(ctx, "plans.start", {})).data["payload"]["plan"] == key
    assert (await auth_client.get("/planner/plans")).json() == [revised.data, first.data]
    with pytest.raises(ServiceError):
        await plans.show(session, uuid.uuid4(), key)


async def test_handed_off_tasks_are_not_already_done(session, user_id):
    saved = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id), "plans.save", EXAM
    )
    key = uuid.UUID(saved.data["plan"])
    await plans.start(session, user_id, key)
    await job_service.settle(session, key, "done")
    assert (await plans.show(session, user_id))["status"] == "started"
    tasks = await task_service.list_tasks(session, user_id)
    assert tasks[0].priority == TaskPriority.HIGH
    for task in tasks:
        await task_service.update_task(
            session, user_id, task.id, TaskUpdate(status=TaskStatus.DONE)
        )
    assert (await plans.show(session, user_id))["status"] == "done"


@pytest.mark.parametrize("scenario", ["failed", "skipped", "saved"])
async def test_confirmation_is_the_same_on_screen_in_speech_and_in_history(
    session, user_id, scenario
):
    routing = (
        {}
        if scenario == "skipped"
        else {"plans.save": EXAM if scenario == "saved" else {"tasks": []}}
    )
    model = FakeProvider(["I have sa", "ved a plan."], tool_routing=routing)
    events = await _collect(
        _orchestrator(model), session, _request(user_id, "Turn this into a plan")
    )
    text = "".join(e.text for e in events if isinstance(e, TokenEvent))
    done = events[-1]
    message = await session.get(Message, done.message_id)
    assert text == done.speech_text == message.content == message.speech_text
    cards = [p for e in message.trace["events"] for p in e.get("plans", [])]
    if scenario == "saved":
        assert "I have saved a plan." in text  # true, so its own words stand
        assert cards == [await plans.show(session, user_id)]
    else:
        assert "saved" not in text and "save" in text
        assert cards == []


async def test_spoken_commands_follow_the_plan_without_starting_work(session, user_id):
    saved = await get_manager().invoke(
        ToolContext(session=session, user_id=user_id), "plans.save", EXAM
    )
    for words, status in [
        ("Show my plan.", "draft"),
        ("Change the exam task to Tuesday", "draft"),
        ("Approve it", "approved"),
        ("What is the status of my plan?", "approved"),
        ("Start it", "approved"),
    ]:
        events = await _collect(
            _orchestrator(FakeProvider()),
            session,
            _request(user_id, words, input_modality=Modality.VOICE),
        )
        current = await plans.show(session, user_id)
        assert (current["plan"], current["status"]) == (saved.data["plan"], status)
        if words == "Show my plan.":
            assert "Prepare for CS exam" in events[-1].speech_text
        if words == "Start it":
            assert any(
                isinstance(e, ApprovalEvent) and e.payload["plan"] == saved.data["plan"]
                for e in events
            )
        else:
            assert any(
                isinstance(e, TraceStreamEvent) and e.detail.get("plans") == [current]
                for e in events
            )
    assert current["version"] == 2
    assert not await task_service.list_tasks(session, user_id)


async def test_review_uses_authoritative_plan_for_delegate_and_pinned_account(
    session, user_id, monkeypatch
):
    ctx = ToolContext(session=session, user_id=user_id, request="Have Claude review the plan")
    manager = get_manager()
    saved = await manager.invoke(ctx, "plans.save", EXAM)
    registry = _registry(FakeProvider())
    reviewer = FakeProvider(["Looks good."], name="claude_cli")
    registry.register("claude_cli", reviewer)
    monkeypatch.setattr("ray.tools.provider_tools.get_registry", lambda: registry)
    args = {"providers": ["Claude"], "task": "Retyped, wrong tasks"}
    result = await manager.invoke(ctx, "providers.ask", args)
    assert result.ok
    await _collect(Orchestrator(providers=registry), session, _request(user_id, ctx.request))
    prompts = [call.messages[-1].content for call in reviewer.calls]
    assert len(prompts) == 2
    for prompt in prompts:
        assert "Retyped" not in prompt and json.loads(prompt.splitlines()[-1]) == saved.data
    missing = await manager.invoke(ctx, "providers.ask", {**args, "plan": str(uuid.uuid4())})
    assert not missing.ok and len(reviewer.calls) == 2


async def test_missing_write_cannot_pass_as_done(session, user_id):
    events = await _collect(
        _orchestrator(FakeProvider(["Done!"])), session, _request(user_id, "Save the plan")
    )
    assert events[-1].speech_text == "I didn't save a plan this turn."
    events = await _collect(
        _orchestrator(FakeProvider(["Which date is the new deadline?"])),
        session,
        _request(user_id, "Update the plan with my new deadline"),
    )
    assert events[-1].speech_text == "Which date is the new deadline?"
    assert not await job_service.plan_jobs(session, user_id)


async def test_review_by_id_uses_that_version_instead_of_a_newer_plan(session, user_id):
    ctx = ToolContext(session=session, user_id=user_id)
    manager = get_manager()
    old = await manager.invoke(ctx, "plans.save", EXAM)
    await manager.invoke(ctx, "plans.save", {**EXAM, "title": "Other plan"})
    request = f"Ask Claude to review plan {old.data['plan']}"
    assert plans.review_requested(request)
    prompt = await plans.review_prompt(session, user_id, request)
    assert json.loads(prompt.splitlines()[-1]) == old.data


def test_missing_plan_title_and_deadline_alias():
    plan = plans.parse({"tasks": {"title": "Study", "deadline": "2026-12-22"}})
    assert plan.title == "Study"
    assert plan.tasks[0].due.isoformat().startswith("2026-12-22T23:59")
