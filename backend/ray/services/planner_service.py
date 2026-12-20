"""Personal planner data layer: habits, routines, courses, study sessions, and analytics."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import get_settings
from ray.db.models import (
    PlannerCourse,
    PlannerHabit,
    PlannerHabitLog,
    PlannerRoutineItem,
    PlannerRoutineLog,
    PlannerStudySession,
    Task,
)
from ray.domain.enums import MemoryCategory, TaskStatus
from ray.schemas import (
    PlannerCourseCreate,
    PlannerCourseRead,
    PlannerCourseUpdate,
    PlannerDaySummary,
    PlannerHabitCreate,
    PlannerHabitLogRead,
    PlannerHabitLogWrite,
    PlannerHabitRead,
    PlannerHabitUpdate,
    PlannerRoutineCreate,
    PlannerRoutineLogRead,
    PlannerRoutineLogWrite,
    PlannerRoutineRead,
    PlannerRoutineUpdate,
    PlannerStateRead,
    PlannerStudySessionCreate,
    PlannerStudySessionRead,
)
from ray.services import memory_service


def _user_today() -> date:
    zone = ZoneInfo(get_settings().user_timezone)
    return datetime.now(zone).date()


def compute_streaks(completed_dates: set[date], today: date) -> tuple[int, int]:
    """Compute (current_streak, best_streak) in consecutive days."""
    if not completed_dates:
        return 0, 0
    ordered = sorted(completed_dates)
    best = 1
    run = 1
    for prev, curr in pairwise(ordered):
        if curr == prev + timedelta(days=1):
            run += 1
            best = max(best, run)
        else:
            run = 1
    cursor = today if today in completed_dates else today - timedelta(days=1)
    current = 0
    while cursor in completed_dates:
        current += 1
        cursor -= timedelta(days=1)
    return current, best


# -- habits -----------------------------------------------------------------


async def create_habit(
    session: AsyncSession, user_id: uuid.UUID, data: PlannerHabitCreate
) -> PlannerHabitRead:
    habit = PlannerHabit(user_id=user_id, **data.model_dump())
    session.add(habit)
    await session.flush()
    await session.refresh(habit)
    return PlannerHabitRead.model_validate(habit)


async def update_habit(
    session: AsyncSession,
    user_id: uuid.UUID,
    habit_id: uuid.UUID,
    data: PlannerHabitUpdate,
) -> PlannerHabitRead | None:
    habit = (
        await session.execute(
            select(PlannerHabit).where(PlannerHabit.id == habit_id, PlannerHabit.user_id == user_id)
        )
    ).scalar_one_or_none()
    if habit is None:
        return None
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(habit, field, value)
    await session.flush()
    await session.refresh(habit)
    return PlannerHabitRead.model_validate(habit)


async def delete_habit(session: AsyncSession, user_id: uuid.UUID, habit_id: uuid.UUID) -> bool:
    habit = (
        await session.execute(
            select(PlannerHabit).where(PlannerHabit.id == habit_id, PlannerHabit.user_id == user_id)
        )
    ).scalar_one_or_none()
    if habit is None:
        return False
    await session.delete(habit)
    return True


async def upsert_habit_log(
    session: AsyncSession,
    user_id: uuid.UUID,
    habit_id: uuid.UUID,
    data: PlannerHabitLogWrite,
) -> PlannerHabitLogRead | None:
    habit = (
        await session.execute(
            select(PlannerHabit).where(PlannerHabit.id == habit_id, PlannerHabit.user_id == user_id)
        )
    ).scalar_one_or_none()
    if habit is None:
        return None
    completed = data.completed if data.completed is not None else data.count >= habit.target_count
    count = data.count
    if completed and count == 0:
        count = habit.target_count
    stmt = (
        insert(PlannerHabitLog)
        .values(
            id=uuid.uuid4(),
            user_id=user_id,
            habit_id=habit_id,
            log_date=data.log_date,
            count=count,
            completed=completed,
            note=data.note,
        )
        .on_conflict_do_update(
            constraint="uq_planner_habit_log_day",
            set_={"count": count, "completed": completed, "note": data.note},
        )
        .returning(PlannerHabitLog)
    )
    row = (await session.execute(stmt)).scalar_one()
    await session.flush()
    return PlannerHabitLogRead.model_validate(row)


# -- routines ---------------------------------------------------------------


async def create_routine(
    session: AsyncSession, user_id: uuid.UUID, data: PlannerRoutineCreate
) -> PlannerRoutineRead:
    item = PlannerRoutineItem(user_id=user_id, **data.model_dump())
    session.add(item)
    await session.flush()
    await session.refresh(item)
    return PlannerRoutineRead.model_validate(item)


async def update_routine(
    session: AsyncSession,
    user_id: uuid.UUID,
    routine_id: uuid.UUID,
    data: PlannerRoutineUpdate,
) -> PlannerRoutineRead | None:
    item = (
        await session.execute(
            select(PlannerRoutineItem).where(
                PlannerRoutineItem.id == routine_id, PlannerRoutineItem.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if item is None:
        return None
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    await session.flush()
    await session.refresh(item)
    return PlannerRoutineRead.model_validate(item)


async def delete_routine(session: AsyncSession, user_id: uuid.UUID, routine_id: uuid.UUID) -> bool:
    item = (
        await session.execute(
            select(PlannerRoutineItem).where(
                PlannerRoutineItem.id == routine_id, PlannerRoutineItem.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if item is None:
        return False
    await session.delete(item)
    return True


async def upsert_routine_log(
    session: AsyncSession,
    user_id: uuid.UUID,
    routine_id: uuid.UUID,
    data: PlannerRoutineLogWrite,
) -> PlannerRoutineLogRead | None:
    item = (
        await session.execute(
            select(PlannerRoutineItem).where(
                PlannerRoutineItem.id == routine_id, PlannerRoutineItem.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if item is None:
        return None
    stmt = (
        insert(PlannerRoutineLog)
        .values(
            id=uuid.uuid4(),
            user_id=user_id,
            routine_id=routine_id,
            log_date=data.log_date,
            completed=data.completed,
        )
        .on_conflict_do_update(
            constraint="uq_planner_routine_log_day",
            set_={"completed": data.completed},
        )
        .returning(PlannerRoutineLog)
    )
    row = (await session.execute(stmt)).scalar_one()
    await session.flush()
    return PlannerRoutineLogRead.model_validate(row)


# -- courses & study sessions -----------------------------------------------


async def create_course(
    session: AsyncSession, user_id: uuid.UUID, data: PlannerCourseCreate
) -> PlannerCourseRead:
    course = PlannerCourse(user_id=user_id, **data.model_dump())
    session.add(course)
    await session.flush()
    await session.refresh(course)
    return PlannerCourseRead.model_validate(course)


async def update_course(
    session: AsyncSession,
    user_id: uuid.UUID,
    course_id: uuid.UUID,
    data: PlannerCourseUpdate,
) -> PlannerCourseRead | None:
    course = (
        await session.execute(
            select(PlannerCourse).where(
                PlannerCourse.id == course_id, PlannerCourse.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if course is None:
        return None
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(course, field, value)
    await session.flush()
    await session.refresh(course)
    return PlannerCourseRead.model_validate(course)


async def delete_course(session: AsyncSession, user_id: uuid.UUID, course_id: uuid.UUID) -> bool:
    course = (
        await session.execute(
            select(PlannerCourse).where(
                PlannerCourse.id == course_id, PlannerCourse.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if course is None:
        return False
    await session.delete(course)
    return True


async def create_study_session(
    session: AsyncSession, user_id: uuid.UUID, data: PlannerStudySessionCreate
) -> PlannerStudySessionRead:
    if data.course_id is not None:
        exists = (
            await session.execute(
                select(PlannerCourse.id).where(
                    PlannerCourse.id == data.course_id, PlannerCourse.user_id == user_id
                )
            )
        ).scalar_one_or_none()
        if exists is None:
            raise ValueError("Course not found")
    if data.task_id is not None:
        task_exists = (
            await session.execute(
                select(Task.id).where(Task.id == data.task_id, Task.user_id == user_id)
            )
        ).scalar_one_or_none()
        if task_exists is None:
            raise ValueError("Task not found")
    record = PlannerStudySession(user_id=user_id, **data.model_dump())
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return PlannerStudySessionRead.model_validate(record)


async def delete_study_session(
    session: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID
) -> bool:
    record = (
        await session.execute(
            select(PlannerStudySession).where(
                PlannerStudySession.id == session_id, PlannerStudySession.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if record is None:
        return False
    await session.delete(record)
    return True


# -- full planner state & analytics -----------------------------------------


async def get_state(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    days: int = 35,
    anchor: date | None = None,
) -> PlannerStateRead:
    today = anchor or _user_today()
    first_day = today - timedelta(days=days - 1)
    streak_since = today - timedelta(days=365)

    habit_rows = (
        (
            await session.execute(
                select(PlannerHabit)
                .where(PlannerHabit.user_id == user_id, PlannerHabit.archived.is_(False))
                .order_by(PlannerHabit.sort_order.asc(), PlannerHabit.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    habit_log_rows = (
        (
            await session.execute(
                select(PlannerHabitLog).where(
                    PlannerHabitLog.user_id == user_id,
                    PlannerHabitLog.log_date >= streak_since,
                )
            )
        )
        .scalars()
        .all()
    )
    logs_by_habit: dict[uuid.UUID, list[PlannerHabitLog]] = defaultdict(list)
    habits_done_by_day: dict[date, int] = defaultdict(int)
    active_habit_ids = {h.id for h in habit_rows}
    for log in habit_log_rows:
        logs_by_habit[log.habit_id].append(log)
        if log.habit_id in active_habit_ids and log.completed and log.log_date >= first_day:
            habits_done_by_day[log.log_date] += 1

    habits: list[PlannerHabitRead] = []
    for habit in habit_rows:
        all_logs = logs_by_habit.get(habit.id, [])
        done_dates = {entry.log_date for entry in all_logs if entry.completed}
        current_streak, best_streak = compute_streaks(done_dates, today)
        window_logs = [
            PlannerHabitLogRead.model_validate(entry)
            for entry in sorted(all_logs, key=lambda item: item.log_date)
            if entry.log_date >= first_day
        ]
        habits.append(
            PlannerHabitRead(
                id=habit.id,
                name=habit.name,
                icon=habit.icon,
                unit=habit.unit,
                target_count=habit.target_count,
                schedule=habit.schedule,
                sort_order=habit.sort_order,
                archived=habit.archived,
                current_streak=current_streak,
                best_streak=best_streak,
                logs=window_logs,
            )
        )

    routine_rows = (
        (
            await session.execute(
                select(PlannerRoutineItem)
                .where(
                    PlannerRoutineItem.user_id == user_id,
                    PlannerRoutineItem.archived.is_(False),
                )
                .order_by(PlannerRoutineItem.sort_order.asc(), PlannerRoutineItem.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    routine_log_rows = (
        (
            await session.execute(
                select(PlannerRoutineLog).where(
                    PlannerRoutineLog.user_id == user_id,
                    PlannerRoutineLog.log_date >= first_day,
                )
            )
        )
        .scalars()
        .all()
    )
    logs_by_routine: dict[uuid.UUID, list[PlannerRoutineLogRead]] = defaultdict(list)
    routines_done_by_day: dict[date, int] = defaultdict(int)
    active_routine_ids = {r.id for r in routine_rows}
    for rlog in sorted(routine_log_rows, key=lambda item: item.log_date):
        logs_by_routine[rlog.routine_id].append(PlannerRoutineLogRead.model_validate(rlog))
        if rlog.routine_id in active_routine_ids and rlog.completed:
            routines_done_by_day[rlog.log_date] += 1

    routines = [
        PlannerRoutineRead(
            id=item.id,
            period=item.period,
            title=item.title,
            duration_minutes=item.duration_minutes,
            sort_order=item.sort_order,
            archived=item.archived,
            logs=logs_by_routine.get(item.id, []),
        )
        for item in routine_rows
    ]

    courses = [
        PlannerCourseRead.model_validate(course)
        for course in (
            await session.execute(
                select(PlannerCourse)
                .where(PlannerCourse.user_id == user_id, PlannerCourse.archived.is_(False))
                .order_by(PlannerCourse.term.asc(), PlannerCourse.code.asc())
            )
        ).scalars()
    ]

    study_rows = (
        (
            await session.execute(
                select(PlannerStudySession)
                .where(
                    PlannerStudySession.user_id == user_id,
                    PlannerStudySession.session_date >= first_day,
                )
                .order_by(
                    PlannerStudySession.session_date.desc(),
                    PlannerStudySession.created_at.desc(),
                )
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    study_sessions = [PlannerStudySessionRead.model_validate(row) for row in study_rows]
    study_minutes_by_day: dict[date, int] = defaultdict(int)
    for row in study_rows:
        study_minutes_by_day[row.session_date] += row.duration_minutes

    zone = ZoneInfo(get_settings().user_timezone)
    done_tasks = (
        (
            await session.execute(
                select(Task.completed_at).where(
                    Task.user_id == user_id,
                    Task.status == TaskStatus.DONE,
                    Task.completed_at.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    tasks_done_by_day: dict[date, int] = defaultdict(int)
    for completed_at in done_tasks:
        if completed_at is not None:
            local_day = completed_at.astimezone(zone).date()
            if local_day >= first_day:
                tasks_done_by_day[local_day] += 1

    goals = await memory_service.list_memories(
        session, user_id, category=MemoryCategory.GOAL, limit=50
    )
    project_memories = await memory_service.list_memories(
        session, user_id, category=MemoryCategory.PROJECT, limit=50
    )

    day_summaries = [
        PlannerDaySummary(
            day=first_day + timedelta(days=offset),
            tasks_done=tasks_done_by_day.get(first_day + timedelta(days=offset), 0),
            habits_done=habits_done_by_day.get(first_day + timedelta(days=offset), 0),
            habits_total=len(habits),
            routines_done=routines_done_by_day.get(first_day + timedelta(days=offset), 0),
            routines_total=len(routines),
            study_minutes=study_minutes_by_day.get(first_day + timedelta(days=offset), 0),
        )
        for offset in range(days)
    ]

    return PlannerStateRead(
        today=today,
        habits=habits,
        routines=routines,
        courses=courses,
        study_sessions=study_sessions,
        goals=goals,
        project_memories=project_memories,
        days=day_summaries,
    )
