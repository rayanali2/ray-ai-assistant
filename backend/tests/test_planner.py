"""Planner API tests: brain dump extraction plus persistent habits, routines, courses, and goals."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from ray.api.routes import planner
from ray.core import plans
from ray.domain.enums import TaskStatus
from ray.llm.base import Completion
from ray.schemas import PlannerHabitCreate, PlannerRoutineCreate, TaskCreate
from ray.services import planner_service, task_service
from ray.services.planner_service import compute_streaks

ZONE = ZoneInfo("America/Toronto")
TEXT = "Econ essay is due Friday at 3, and call the dentist sometime."


def _raw(**item: object) -> str:
    return json.dumps({"proposals": [{"kind": "task", "title": "Econ essay", **item}]})


@pytest.mark.parametrize(
    ("when", "start", "kept"),
    [
        ("Friday at 3", "2026-12-25T15:00:00", "2026-12-25T15:00:00-05:00"),
        ("friday at 3,", "2026-12-25T15:00:00", "2026-12-25T15:00:00-05:00"),
        ("Friday at 3", "2026-12-24T15:00:00", None),  # A Thursday.
        ("next Tuesday", "2026-12-29T15:00:00", None),  # Never said.
        ("", "2026-12-25T15:00:00", None),
    ],
)
def test_a_date_is_kept_only_when_the_text_gives_it(
    when: str, start: str, kept: str | None
) -> None:
    item = planner.checked(_raw(when=when, start=start), TEXT, ZONE).proposals[0]
    assert (item.start.isoformat() if item.start else None) == kept


def test_compute_streaks_counts_current_and_best() -> None:
    today = date(2027, 1, 10)
    assert compute_streaks(set(), today) == (0, 0)
    # 3-day past run, gap, then 2-day run ending today.
    dates = {
        date(2027, 1, 2),
        date(2027, 1, 3),
        date(2027, 1, 4),
        date(2027, 1, 9),
        date(2027, 1, 10),
    }
    assert compute_streaks(dates, today) == (2, 3)
    # Streak ending yesterday is still active until today passes.
    assert compute_streaks({date(2027, 1, 8), date(2027, 1, 9)}, today) == (2, 2)


async def test_suggesting_saves_nothing(
    auth_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = Completion(text=f"```json\n{_raw()}\n```", provider="mock", model="mock")
    monkeypatch.setattr(planner.get_registry(), "complete", AsyncMock(return_value=answer))
    body = {"text": TEXT, "timezone": "America/Toronto"}
    response = await auth_client.post("/planner/extract", json=body)
    assert [item["title"] for item in response.json()["proposals"]] == ["Econ essay"]
    assert (await auth_client.get("/tasks?include_done=true")).json() == []
    assert (await auth_client.get("/calendar")).json() == []


async def test_it_needs_the_token(client: AsyncClient) -> None:
    assert (await client.post("/planner/extract", json={"text": "x"})).status_code == 401
    assert (await client.get("/planner/state")).status_code == 401


async def test_empty_planner_state_has_no_fake_data(auth_client: AsyncClient) -> None:
    res = await auth_client.get("/planner/state?days=14")
    assert res.status_code == 200
    body = res.json()
    assert body["habits"] == []
    assert body["routines"] == []
    assert body["courses"] == []
    assert body["study_sessions"] == []
    assert body["goals"] == []
    assert len(body["days"]) == 14


async def test_habits_crud_logging_and_streaks(auth_client: AsyncClient) -> None:
    today = date(2027, 1, 15)
    created = await auth_client.post(
        "/planner/habits",
        json={"name": "Water", "icon": "droplets", "unit": "glasses", "target_count": 8},
    )
    assert created.status_code == 201
    habit_id = created.json()["id"]

    # Log yesterday and today to build a 2-day streak.
    for offset, count in ((1, 8), (0, 8)):
        log_res = await auth_client.put(
            f"/planner/habits/{habit_id}/log",
            json={"log_date": (today - timedelta(days=offset)).isoformat(), "count": count},
        )
        assert log_res.status_code == 200
        assert log_res.json()["completed"] is True

    # Upsert same day with lower count marks incomplete.
    down = await auth_client.put(
        f"/planner/habits/{habit_id}/log",
        json={"log_date": today.isoformat(), "count": 3},
    )
    assert down.status_code == 200
    assert down.json()["completed"] is False

    # Re-complete today.
    await auth_client.put(
        f"/planner/habits/{habit_id}/log",
        json={"log_date": today.isoformat(), "count": 8},
    )

    state = (await auth_client.get(f"/planner/state?days=14&anchor={today.isoformat()}")).json()
    assert len(state["habits"]) == 1
    assert state["habits"][0]["current_streak"] == 2
    assert state["habits"][0]["best_streak"] == 2
    assert state["days"][-1]["habits_done"] == 1
    assert state["days"][-1]["habits_total"] == 1

    patched = await auth_client.patch(f"/planner/habits/{habit_id}", json={"target_count": 10})
    assert patched.status_code == 200
    assert patched.json()["target_count"] == 10

    deleted = await auth_client.delete(f"/planner/habits/{habit_id}")
    assert deleted.status_code == 204


async def test_routines_courses_study_sessions_and_goals(auth_client: AsyncClient) -> None:
    today = date(2027, 2, 1)

    # Morning & evening routine items
    morning = await auth_client.post(
        "/planner/routines",
        json={"period": "morning", "title": "Hydrate & plan top 3", "duration_minutes": 10},
    )
    evening = await auth_client.post(
        "/planner/routines",
        json={"period": "evening", "title": "Review tomorrow", "duration_minutes": 5},
    )
    assert morning.status_code == 201
    assert evening.status_code == 201
    m_id = morning.json()["id"]
    log_res = await auth_client.put(
        f"/planner/routines/{m_id}/log",
        json={"log_date": today.isoformat(), "completed": True},
    )
    assert log_res.status_code == 200
    assert log_res.json()["completed"] is True

    # Course + study session
    course = await auth_client.post(
        "/planner/courses",
        json={"code": "CS 246", "name": "Object-Oriented Software", "term": "Winter 2027"},
    )
    assert course.status_code == 201
    course_id = course.json()["id"]
    study = await auth_client.post(
        "/planner/study-sessions",
        json={
            "course_id": course_id,
            "topic": "Pointers & RAII practice",
            "duration_minutes": 60,
            "session_date": today.isoformat(),
        },
    )
    assert study.status_code == 201

    # Goal connects with Ray's real memories
    goal = await auth_client.post(
        "/planner/goals",
        json={"content": "Ship GMI v1 milestone in Winter 2027", "importance": 5},
    )
    assert goal.status_code == 201
    assert goal.json()["category"] == "goal"

    state = (await auth_client.get(f"/planner/state?days=7&anchor={today.isoformat()}")).json()
    assert len(state["routines"]) == 2
    assert len(state["courses"]) == 1
    assert len(state["study_sessions"]) == 1
    assert len(state["goals"]) == 1
    assert state["days"][-1]["routines_done"] == 1
    assert state["days"][-1]["routines_total"] == 2
    assert state["days"][-1]["study_minutes"] == 60

    # Verify the goal is really stored in Ray's memory store
    memories = (await auth_client.get("/memory?category=goal")).json()
    assert any("Ship GMI v1 milestone" in item["content"] for item in memories)

    study_id = study.json()["id"]
    assert (await auth_client.delete(f"/planner/study-sessions/{study_id}")).status_code == 204
    assert (await auth_client.delete(f"/planner/courses/{course_id}")).status_code == 204
    assert (await auth_client.delete(f"/planner/routines/{m_id}")).status_code == 204


def test_toronto_timezone_edge_cases_dst_and_boundaries() -> None:
    tz = "America/Toronto"
    # Late evening in Toronto is already the next day in UTC.
    late_jan31_utc = datetime(2027, 2, 1, 4, 30, tzinfo=UTC)  # 2027-01-31 23:30 EST
    assert planner_service.local_day_of(late_jan31_utc, tz) == date(2027, 1, 31)
    assert planner_service.user_today(tz, now=late_jan31_utc) == date(2027, 1, 31)

    # Exact Toronto midnight starts the new day.
    midnight_feb1_utc = datetime(2027, 2, 1, 5, 0, tzinfo=UTC)  # 2027-02-01 00:00 EST
    assert planner_service.local_day_of(midnight_feb1_utc, tz) == date(2027, 2, 1)

    # End of year late evening (Dec 31 23:45 EST = Jan 1 04:45 UTC).
    nye_utc = datetime(2027, 1, 1, 4, 45, tzinfo=UTC)
    assert planner_service.local_day_of(nye_utc, tz) == date(2026, 12, 31)
    next_year = planner_service.preserve_time_on_day(nye_utc, date(2027, 1, 1), tz)
    assert next_year.date() == date(2027, 1, 1)
    assert (next_year.hour, next_year.minute) == (23, 45)

    # March 2027 DST spring-forward (2027-03-14 is a 23-hour day in America/Toronto).
    spring_start, spring_end = planner_service.day_bounds(date(2027, 3, 14), tz)
    assert spring_start.utcoffset() == timedelta(hours=-5)
    assert spring_end.utcoffset() == timedelta(hours=-4)
    assert (spring_end.astimezone(UTC) - spring_start.astimezone(UTC)) == timedelta(hours=23)
    spring_eod = planner_service.end_of_day(date(2027, 3, 14), tz)
    assert spring_eod.utcoffset() == timedelta(hours=-4)
    assert (spring_eod.hour, spring_eod.minute) == (23, 59)

    # Nonexistent 02:30 local wall time on spring-forward resolves cleanly past the gap.
    pre_dst = datetime(2027, 3, 13, 2, 30, tzinfo=ZONE)
    moved_gap = planner_service.preserve_time_on_day(pre_dst, date(2027, 3, 14), tz)
    assert moved_gap.date() == date(2027, 3, 14)
    assert moved_gap.utcoffset() == timedelta(hours=-4)
    assert (moved_gap.hour, moved_gap.minute) == (3, 30)

    # November 2027 DST fall-back (2027-11-07 is a 25-hour day in America/Toronto).
    fall_start, fall_end = planner_service.day_bounds(date(2027, 11, 7), tz)
    assert fall_start.utcoffset() == timedelta(hours=-4)
    assert fall_end.utcoffset() == timedelta(hours=-5)
    assert (fall_end.astimezone(UTC) - fall_start.astimezone(UTC)) == timedelta(hours=25)
    fall_eod = planner_service.end_of_day(date(2027, 11, 7), tz)
    assert fall_eod.utcoffset() == timedelta(hours=-5)


async def test_voice_planner_service_helpers(session: AsyncSession, user_id: uuid.UUID) -> None:
    tz = "America/Toronto"
    today = date(2027, 1, 31)

    overdue = await task_service.create_task(
        session,
        user_id,
        TaskCreate(title="Late report", deadline=datetime(2027, 1, 29, 17, 0, tzinfo=ZONE)),
    )
    due_today = await task_service.create_task(
        session,
        user_id,
        TaskCreate(
            title="Jan 31 late night",
            # 2027-02-01 04:30 UTC is 2027-01-31 23:30 EST
            deadline=datetime(2027, 2, 1, 4, 30, tzinfo=UTC),
        ),
    )

    due_list = await planner_service.tasks_due_on(session, user_id, today, tz_name=tz)
    assert [t.id for t in due_list] == [due_today.id]
    late_list = await planner_service.overdue_tasks(session, user_id, as_of=today, tz_name=tz)
    assert [t.id for t in late_list] == [overdue.id]

    counts = planner_service.day_task_counts(
        await task_service.list_tasks(session, user_id, include_done=True), today, tz_name=tz
    )
    assert (counts.overdue_before_day, counts.due_on_day, counts.done_on_day) == (1, 1, 0)
    assert counts.open_for_day == 2 and counts.total_for_day == 2

    # Move task to tomorrow across month boundary (Jan 31 -> Feb 1), preserving 23:30 local time.
    moved = await planner_service.move_task_to_tomorrow(
        session, user_id, due_today.id, today=today, tz_name=tz
    )
    assert moved is not None and moved.deadline is not None
    assert planner_service.local_day_of(moved.deadline, tz) == date(2027, 2, 1)
    assert (moved.deadline.astimezone(ZONE).hour, moved.deadline.astimezone(ZONE).minute) == (
        23,
        30,
    )

    renamed = await planner_service.rename_task(session, user_id, overdue.id, "  Updated report  ")
    assert renamed is not None and renamed.title == "Updated report"

    completed = await planner_service.complete_task(session, user_id, overdue.id, done=True)
    assert completed is not None and completed.status is TaskStatus.DONE

    assert await planner_service.delete_task(session, user_id, due_today.id) is True

    # Habit logging by id and by name + increment
    water = await planner_service.create_habit(
        session,
        user_id,
        PlannerHabitCreate(name="Water", icon="droplets", unit="glasses", target_count=8),
    )
    reading = await planner_service.create_habit(
        session,
        user_id,
        PlannerHabitCreate(name="Reading", icon="book", unit="min", target_count=30),
    )
    first_log = await planner_service.log_habit(
        session, user_id, water.id, increment=3, log_date=today, tz_name=tz
    )
    assert first_log is not None and first_log.count == 3 and first_log.completed is False
    second_log = await planner_service.log_habit_by_name(
        session, user_id, "water", increment=5, log_date=today, tz_name=tz
    )
    assert second_log is not None and second_log.count == 8 and second_log.completed is True

    reordered = await planner_service.reorder_habits(session, user_id, [reading.id, water.id])
    assert [h.id for h in reordered] == [reading.id, water.id]
    assert [h.sort_order for h in reordered] == [0, 1]

    routine = await planner_service.create_routine(
        session, user_id, PlannerRoutineCreate(period="morning", title="Plan top 3")
    )
    rlog = await planner_service.log_routine_item(
        session, user_id, routine.id, completed=True, log_date=today, tz_name=tz
    )
    assert rlog is not None and rlog.completed is True
    await session.commit()


async def test_habit_and_routine_reorder_endpoints_and_state_timezone(
    auth_client: AsyncClient,
) -> None:
    h1 = (await auth_client.post("/planner/habits", json={"name": "Water"})).json()
    h2 = (await auth_client.post("/planner/habits", json={"name": "Reading"})).json()
    reordered = await auth_client.put(
        "/planner/habits/reorder", json={"habit_ids": [h2["id"], h1["id"]]}
    )
    assert reordered.status_code == 200
    assert [h["id"] for h in reordered.json()] == [h2["id"], h1["id"]]

    r1 = (
        await auth_client.post("/planner/routines", json={"period": "morning", "title": "First"})
    ).json()
    r2 = (
        await auth_client.post("/planner/routines", json={"period": "morning", "title": "Second"})
    ).json()
    r_reordered = await auth_client.put(
        "/planner/routines/reorder",
        json={"period": "morning", "routine_ids": [r2["id"], r1["id"]]},
    )
    assert r_reordered.status_code == 200
    assert [r["id"] for r in r_reordered.json()] == [r2["id"], r1["id"]]

    state = (await auth_client.get("/planner/state?days=7")).json()
    assert state["timezone"]
    assert [h["name"] for h in state["habits"]] == ["Reading", "Water"]


async def test_plan_open_edit_review_approve_start_lifecycle(
    auth_client: AsyncClient,
    session: AsyncSession,
    user_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = await plans.save(
        session,
        user_id,
        plans.parse(
            {
                "title": "Term Prep",
                "goals": ["Finish syllabus review"],
                "tasks": [
                    {"key": "notes", "title": "Organize course notes", "priority": "high"},
                    {"key": "sched", "title": "Block study hours", "depends_on": ["notes"]},
                ],
            }
        ),
        request="Plan term prep",
        conversation_id=None,
        workspace_id=None,
    )
    plan_id = saved["plan"]

    # Open
    opened = await auth_client.get(f"/planner/plans/{plan_id}")
    assert opened.status_code == 200
    assert opened.json()["status"] == "draft"

    # Edit
    edited = await auth_client.patch(
        f"/planner/plans/{plan_id}",
        json={
            "version": 1,
            "title": "Winter 2027 Term Prep",
            "goals": ["Finish syllabus review", "Keep weekly pace"],
            "tasks": [
                {
                    "key": "notes",
                    "title": "Organize CS 246 notes",
                    "priority": "high",
                    "due": "2027-01-12",
                },
                {
                    "key": "sched",
                    "title": "Block study hours",
                    "depends_on": ["notes"],
                },
            ],
        },
    )
    assert edited.status_code == 200
    assert edited.json()["version"] == 2
    assert edited.json()["title"] == "Winter 2027 Term Prep"

    # Review
    review_reply = Completion(
        text="Add a concrete date to Block study hours.", provider="mock", model="mock"
    )
    monkeypatch.setattr(planner.get_registry(), "complete", AsyncMock(return_value=review_reply))
    reviewed = await auth_client.post(f"/planner/plans/{plan_id}/review", json={})
    assert reviewed.status_code == 200
    assert "Block study hours" in reviewed.json()["feedback"]

    # Approve
    approved = await auth_client.post(f"/planner/plans/{plan_id}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    # Start -> creates personal tasks and transitions to started
    old = await auth_client.post(f"/planner/plans/{plan_id}/start", json={"version": 1})
    assert old.status_code == 409 and "changed since" in old.json()["detail"]
    started = await auth_client.post(f"/planner/plans/{plan_id}/start", json={"version": 2})
    assert started.status_code == 200
    assert started.json()["status"] == "started"

    tasks = (await auth_client.get("/tasks")).json()
    assert len(tasks) == 2

    # Editing a started plan is refused with 409
    refused = await auth_client.patch(
        f"/planner/plans/{plan_id}",
        json={"version": 2, "title": "Too late", "tasks": [{"title": "Changed task"}]},
    )
    assert refused.status_code == 409

    # Finishing all personal tasks transitions plan to done
    for task in tasks:
        await auth_client.patch(f"/tasks/{task['id']}", json={"status": "done"})
    finished = await auth_client.get(f"/planner/plans/{plan_id}")
    assert finished.status_code == 200
    assert finished.json()["status"] == "done"
