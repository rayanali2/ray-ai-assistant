"""Planner API tests: brain dump extraction plus persistent habits, routines, courses, and goals."""

import json
from datetime import date, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient

from ray.api.routes import planner
from ray.llm.base import Completion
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
