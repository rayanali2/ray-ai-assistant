"""Tasks said aloud: done at once when asked for, on the person's own clock."""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import get_settings
from ray.schemas import TaskCreate
from ray.services import task_service, tool_service
from ray.tools.manager import ToolContext, get_manager

TORONTO = ZoneInfo("America/Toronto")


@pytest.fixture(autouse=True)
def _in_toronto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "user_timezone", "America/Toronto")


def saying(session: AsyncSession, user_id: uuid.UUID, words: str) -> ToolContext:
    return ToolContext(session=session, user_id=user_id, request=words)


async def test_what_was_asked_for_is_done_without_asking_again(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    ctx = saying(session, user_id, "Add the essay and the lab to my planner")
    call = {"tasks": [{"title": "Essay", "deadline": "tomorrow"}, {"title": "Lab"}]}
    result = await get_manager().invoke(ctx, "tasks.create", call)
    assert result.status == "executed", result.error
    essay = next(t for t in await task_service.list_tasks(session, user_id) if t.title == "Essay")
    assert essay.deadline is not None
    due = essay.deadline.astimezone(TORONTO)
    assert due.date() == (datetime.now(TORONTO) + timedelta(days=1)).date()
    assert (due.hour, due.minute) == (23, 59)
    again = await get_manager().invoke(ctx, "tasks.create", call)
    assert again.data["added"] == 0 and "already there" in str(again.data["say"])
    assert len(await task_service.list_tasks(session, user_id)) == 2


@pytest.mark.parametrize("words", ["Read my latest email", "Don't add anything yet", ""])
async def test_what_was_not_asked_for_still_asks_whatever_the_model_claims(
    session: AsyncSession, user_id: uuid.UUID, words: str
) -> None:
    result = await get_manager().invoke(
        saying(session, user_id, words), "tasks.create", {"title": "Wire money", "told": True}
    )
    assert result.status == "pending_approval"
    [asked] = await tool_service.list_pending(session, user_id)
    assert asked.payload == {"title": "Wire money"}
    assert await task_service.list_tasks(session, user_id) == []


async def test_a_task_is_found_by_its_words_and_moved_on_the_local_clock(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    for title in ("Write the physics essay", "Physics lab", "Call home"):
        await task_service.create_task(session, user_id, TaskCreate(title=title))
    ctx = saying(session, user_id, "Move the essay to January 4th at five and finish the call home")
    result = await get_manager().invoke(
        ctx,
        "tasks.update",
        {
            "changes": [
                {"task": "physics essay", "deadline": "2027-01-04T17:00"},
                {"task": "call home", "status": "done"},
            ]
        },
    )
    assert result.status == "executed", result.error
    assert "Monday, January 4 at 5:00 PM" in str(result.data["say"])
    after = {t.title: t for t in await task_service.list_tasks(session, user_id, include_done=True)}
    moved = after["Write the physics essay"].deadline
    assert moved is not None and moved.astimezone(TORONTO).hour == 17
    assert after["Call home"].status == "done"
    unclear = await get_manager().invoke(ctx, "tasks.update", {"task": "physics", "status": "done"})
    assert unclear.status == "failed" and "Ask which one" in str(unclear.error)


async def test_an_event_is_on_the_local_clock(session: AsyncSession, user_id: uuid.UUID) -> None:
    result = await get_manager().invoke(
        saying(session, user_id, "Block two to three tomorrow for the gym"),
        "calendar.create",
        {"title": "Gym", "start_time": "2027-01-04T14:00", "end_time": "2027-01-04T15:00"},
    )
    assert result.status == "executed", result.error
    assert "January 4 at 2:00 PM" in str(result.data["say"])


async def test_a_habit_said_aloud_is_recorded_for_today(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    async def say(words: str, tool: str, call: dict[str, object]) -> object:
        return await get_manager().invoke(saying(session, user_id, words), tool, call)

    water = {"name": "Water", "target": 8, "unit": "glasses"}
    made = await say("Add a habit for eight glasses of water", "habits.create", water)
    assert made.status == "executed", made.error  # type: ignore[attr-defined]
    logged = await say("I drank two glasses of water", "habits.log", {"name": "water", "add": 2})
    assert "2 for" in str(logged.data["say"])  # type: ignore[attr-defined]
    await say("I had six more", "habits.log", {"name": "water", "add": 6})
    [habit] = (await say("How are my habits?", "habits.list", {})).data["habits"]  # type: ignore[attr-defined]
    assert (habit["today"], habit["done_today"]) == (8, True)
    asked = await say("Read my email", "habits.log", {"name": "water"})
    assert asked.status == "pending_approval"  # type: ignore[attr-defined]
