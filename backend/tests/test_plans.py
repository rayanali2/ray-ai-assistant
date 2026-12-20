import uuid
from datetime import datetime

import pytest

from ray.core import plans
from ray.domain.enums import TaskPriority, TaskStatus
from ray.schemas import TaskUpdate
from ray.services import job_service, task_service
from ray.services.errors import ServiceError
from ray.tools.manager import ToolContext, get_manager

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
