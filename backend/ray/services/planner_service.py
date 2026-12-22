"""Personal planner data layer: habits, routines, courses, study sessions, and analytics.

Shared rules for both the Planner UI and Ray's voice tools live here so dates,
deadlines, task mutations, and habit/routine logging have one source of truth.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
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
    TaskRead,
    TaskUpdate,
)
from ray.services import memory_service, task_service


def user_zone(tz_name: str | None = None) -> ZoneInfo:
    """Return the owner's IANA time zone (defaults to settings.user_timezone)."""
    return ZoneInfo(tz_name or get_settings().user_timezone)


def user_today(tz_name: str | None = None, *, now: datetime | None = None) -> date:
    """Return today's local calendar date in the owner's time zone."""
    zone = user_zone(tz_name)
    moment = now.astimezone(zone) if now is not None else datetime.now(zone)
    return moment.date()


def _user_today() -> date:
    return user_today()


def local_day_of(dt: datetime, tz_name: str | None = None) -> date:
    """Map an aware (or local-naive) datetime to its calendar date in user_timezone."""
    zone = user_zone(tz_name)
    localized = dt.replace(tzinfo=zone) if dt.tzinfo is None else dt.astimezone(zone)
    return localized.date()


def day_bounds(day: date, tz_name: str | None = None) -> tuple[datetime, datetime]:
    """Return DST-safe [start, next_day_start) bounds for ``day`` in user_timezone."""
    zone = user_zone(tz_name)
    next_day = day + timedelta(days=1)
    start = datetime(day.year, day.month, day.day, 0, 0, tzinfo=zone)
    end = datetime(next_day.year, next_day.month, next_day.day, 0, 0, tzinfo=zone)
    return start, end


def end_of_day(day: date, tz_name: str | None = None) -> datetime:
    """Return 23:59 local time on ``day`` in user_timezone (DST-safe)."""
    zone = user_zone(tz_name)
    return datetime(day.year, day.month, day.day, 23, 59, tzinfo=zone)


def preserve_time_on_day(
    existing: datetime | None, target_day: date, tz_name: str | None = None
) -> datetime:
    """Move ``existing`` to ``target_day`` keeping its local wall-clock time, or 23:59 if none."""
    if existing is None:
        return end_of_day(target_day, tz_name)
    zone = user_zone(tz_name)
    local = existing.replace(tzinfo=zone) if existing.tzinfo is None else existing.astimezone(zone)
    candidate = datetime(
        target_day.year,
        target_day.month,
        target_day.day,
        local.hour,
        local.minute,
        local.second,
        tzinfo=zone,
    )
    # Round-trip through UTC so a spring-forward gap time (e.g. 02:30 on DST start)
    # resolves cleanly to the valid post-transition local time rather than a nonexistent wall time.
    return candidate.astimezone(UTC).astimezone(zone)


@dataclass(frozen=True)
class DayTaskCounts:
    """Single source of truth for task counts on a given calendar day."""

    day: date
    overdue_before_day: int
    due_on_day: int
    done_on_day: int

    @property
    def open_for_day(self) -> int:
        return self.overdue_before_day + self.due_on_day

    @property
    def total_for_day(self) -> int:
        return self.done_on_day + self.open_for_day


def is_task_open(task: TaskRead) -> bool:
    return task.status not in (TaskStatus.DONE, TaskStatus.CANCELLED)


def day_task_counts(
    tasks: Sequence[TaskRead], day: date, *, tz_name: str | None = None
) -> DayTaskCounts:
    """Count overdue, due-on-day, and completed-on-day tasks in user_timezone."""
    overdue = 0
    due = 0
    done = 0
    for task in tasks:
        if task.status is TaskStatus.DONE and task.completed_at is not None:
            if local_day_of(task.completed_at, tz_name) == day:
                done += 1
        elif is_task_open(task) and task.deadline is not None:
            due_day = local_day_of(task.deadline, tz_name)
            if due_day < day:
                overdue += 1
            elif due_day == day:
                due += 1
    return DayTaskCounts(
        day=day,
        overdue_before_day=overdue,
        due_on_day=due,
        done_on_day=done,
    )


async def tasks_due_on(
    session: AsyncSession,
    user_id: uuid.UUID,
    day: date,
    *,
    include_done: bool = False,
    tz_name: str | None = None,
) -> list[TaskRead]:
    """Return tasks whose deadline falls on ``day`` in user_timezone."""
    all_tasks = await task_service.list_tasks(session, user_id, include_done=include_done)
    return [
        task
        for task in all_tasks
        if task.deadline is not None and local_day_of(task.deadline, tz_name) == day
    ]


async def overdue_tasks(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    as_of: date | None = None,
    tz_name: str | None = None,
) -> list[TaskRead]:
    """Return open tasks whose deadline is strictly before ``as_of`` in user_timezone."""
    target = as_of or user_today(tz_name)
    open_tasks = await task_service.list_tasks(session, user_id, include_done=False)
    return [
        task
        for task in open_tasks
        if task.deadline is not None and local_day_of(task.deadline, tz_name) < target
    ]


async def complete_task(
    session: AsyncSession,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    *,
    done: bool = True,
) -> TaskRead | None:
    """Mark a task done (or reopen it to todo)."""
    next_status = TaskStatus.DONE if done else TaskStatus.TODO
    return await task_service.update_task(session, user_id, task_id, TaskUpdate(status=next_status))


async def rename_task(
    session: AsyncSession,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    title: str,
) -> TaskRead | None:
    """Rename a task with a trimmed non-empty title."""
    cleaned = title.strip()
    if not cleaned:
        raise ValueError("Task title cannot be empty.")
    return await task_service.update_task(session, user_id, task_id, TaskUpdate(title=cleaned))


async def reschedule_task(
    session: AsyncSession,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    target_day: date,
    *,
    deadline: datetime | None = None,
    tz_name: str | None = None,
) -> TaskRead | None:
    """Move a task's deadline to ``target_day`` in user_timezone (preserving local wall time)."""
    existing = await task_service.get_task(session, user_id, task_id)
    if existing is None:
        return None
    if deadline is not None:
        zone = user_zone(tz_name)
        new_deadline = (
            deadline.replace(tzinfo=zone) if deadline.tzinfo is None else deadline.astimezone(zone)
        )
    else:
        new_deadline = preserve_time_on_day(existing.deadline, target_day, tz_name)
    return await task_service.update_task(
        session, user_id, task_id, TaskUpdate(deadline=new_deadline)
    )


async def move_task_to_tomorrow(
    session: AsyncSession,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    *,
    today: date | None = None,
    tz_name: str | None = None,
) -> TaskRead | None:
    """Reschedule a task to tomorrow in user_timezone, preserving its local time."""
    base_day = today or user_today(tz_name)
    return await reschedule_task(
        session,
        user_id,
        task_id,
        base_day + timedelta(days=1),
        tz_name=tz_name,
    )


async def delete_task(session: AsyncSession, user_id: uuid.UUID, task_id: uuid.UUID) -> bool:
    """Delete a task owned by ``user_id``."""
    return await task_service.delete_task(session, user_id, task_id)


def compute_streaks(completed_dates: set[date], today: date) -> tuple[int, int]:
    """Compute (current_streak, best_streak) in consecutive days up to ``today``."""
    eligible = {d for d in completed_dates if d <= today}
    if not eligible:
        return 0, 0
    ordered = sorted(eligible)
    best = 1
    run = 1
    for prev, curr in pairwise(ordered):
        if curr == prev + timedelta(days=1):
            run += 1
            best = max(best, run)
        else:
            run = 1
    cursor = today if today in eligible else today - timedelta(days=1)
    current = 0
    while cursor in eligible:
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
    row = (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one()
    await session.flush()
    return PlannerHabitLogRead.model_validate(row)


async def log_habit(
    session: AsyncSession,
    user_id: uuid.UUID,
    habit_id: uuid.UUID,
    *,
    count: int | None = None,
    increment: int | None = None,
    completed: bool | None = None,
    log_date: date | None = None,
    note: str = "",
    tz_name: str | None = None,
) -> PlannerHabitLogRead | None:
    """Log progress for a habit on ``log_date`` (defaults to today in user_timezone).

    Supports setting an exact ``count``, adding ``increment`` to today's current count,
    or marking ``completed`` directly.
    """
    habit = (
        await session.execute(
            select(PlannerHabit).where(PlannerHabit.id == habit_id, PlannerHabit.user_id == user_id)
        )
    ).scalar_one_or_none()
    if habit is None:
        return None
    target_date = log_date or user_today(tz_name)
    existing = (
        await session.execute(
            select(PlannerHabitLog).where(
                PlannerHabitLog.user_id == user_id,
                PlannerHabitLog.habit_id == habit_id,
                PlannerHabitLog.log_date == target_date,
            )
        )
    ).scalar_one_or_none()
    if increment is not None:
        next_count = max(0, min(500, (existing.count if existing else 0) + increment))
    elif count is not None:
        next_count = max(0, min(500, count))
    elif completed is False:
        next_count = 0
    elif completed is True:
        next_count = max(habit.target_count, existing.count if existing else 0)
    else:
        next_count = habit.target_count
    next_completed = completed if completed is not None else next_count >= habit.target_count
    next_note = note if note else (existing.note if existing else "")
    return await upsert_habit_log(
        session,
        user_id,
        habit_id,
        PlannerHabitLogWrite(
            log_date=target_date,
            count=next_count,
            completed=next_completed,
            note=next_note,
        ),
    )


async def log_habit_by_name(
    session: AsyncSession,
    user_id: uuid.UUID,
    name: str,
    *,
    count: int | None = None,
    increment: int | None = None,
    completed: bool | None = None,
    log_date: date | None = None,
    note: str = "",
    tz_name: str | None = None,
) -> PlannerHabitLogRead | None:
    """Find an active habit by name (case-insensitive) and log progress for it."""
    wanted = name.strip().casefold()
    if not wanted:
        return None
    rows = (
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
    exact = [h for h in rows if h.name.strip().casefold() == wanted]
    matches = exact or [h for h in rows if wanted in h.name.strip().casefold()]
    if not matches:
        return None
    return await log_habit(
        session,
        user_id,
        matches[0].id,
        count=count,
        increment=increment,
        completed=completed,
        log_date=log_date,
        note=note,
        tz_name=tz_name,
    )


async def reorder_habits(
    session: AsyncSession, user_id: uuid.UUID, habit_ids: Sequence[uuid.UUID]
) -> list[PlannerHabitRead]:
    """Update sort_order for active habits so they appear in ``habit_ids`` order."""
    rows = (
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
    by_id = {row.id: row for row in rows}
    ordered: list[PlannerHabit] = []
    seen: set[uuid.UUID] = set()
    for hid in habit_ids:
        if hid in by_id and hid not in seen:
            ordered.append(by_id[hid])
            seen.add(hid)
    for row in rows:
        if row.id not in seen:
            ordered.append(row)
    for idx, row in enumerate(ordered):
        row.sort_order = idx
    await session.flush()
    return [PlannerHabitRead.model_validate(row) for row in ordered]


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
    row = (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one()
    await session.flush()
    return PlannerRoutineLogRead.model_validate(row)


async def log_routine_item(
    session: AsyncSession,
    user_id: uuid.UUID,
    routine_id: uuid.UUID,
    *,
    completed: bool = True,
    log_date: date | None = None,
    tz_name: str | None = None,
) -> PlannerRoutineLogRead | None:
    """Mark a routine step done or undone on ``log_date`` (defaults to today in user_timezone)."""
    return await upsert_routine_log(
        session,
        user_id,
        routine_id,
        PlannerRoutineLogWrite(log_date=log_date or user_today(tz_name), completed=completed),
    )


async def reorder_routines(
    session: AsyncSession, user_id: uuid.UUID, period: str, routine_ids: Sequence[uuid.UUID]
) -> list[PlannerRoutineRead]:
    """Update sort_order for active routine items in a given period."""
    rows = (
        (
            await session.execute(
                select(PlannerRoutineItem)
                .where(
                    PlannerRoutineItem.user_id == user_id,
                    PlannerRoutineItem.period == period,
                    PlannerRoutineItem.archived.is_(False),
                )
                .order_by(PlannerRoutineItem.sort_order.asc(), PlannerRoutineItem.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    by_id = {row.id: row for row in rows}
    ordered: list[PlannerRoutineItem] = []
    seen: set[uuid.UUID] = set()
    for rid in routine_ids:
        if rid in by_id and rid not in seen:
            ordered.append(by_id[rid])
            seen.add(rid)
    for row in rows:
        if row.id not in seen:
            ordered.append(row)
    for idx, row in enumerate(ordered):
        row.sort_order = idx
    await session.flush()
    return [PlannerRoutineRead.model_validate(row) for row in ordered]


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

    zone = user_zone()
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
            local_day = local_day_of(completed_at, zone.key)
            if first_day <= local_day <= today:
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
        timezone=zone.key,
        habits=habits,
        routines=routines,
        courses=courses,
        study_sessions=study_sessions,
        goals=goals,
        project_memories=project_memories,
        days=day_summaries,
    )
