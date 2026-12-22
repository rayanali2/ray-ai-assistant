"""The person's own tasks and calendar: said once, done once.

Adding, moving or finishing something in the person's own planner stays on this machine and
can be undone there, so it is done without a second question when their own words asked for
it. When a model came up with it by itself, or read it somewhere, it asks (ADR-0014).
"""

import re
import uuid
from datetime import datetime
from typing import Any, cast, get_args
from zoneinfo import ZoneInfo

from ray.config import get_settings
from ray.core.plans import deadline
from ray.domain.enums import TaskPriority, TaskStatus
from ray.schemas import (
    CalendarEventCreate,
    HabitSchedule,
    PlannerHabitCreate,
    TaskCreate,
    TaskRead,
    TaskUpdate,
)
from ray.services import calendar_service, planner_service, task_service
from ray.services.errors import ServiceError
from ray.tools.manager import Tool, ToolContext

Args = dict[str, object]
MOST = 25
"""Changes in one call. More than this was not said in one breath."""

_ADD = re.compile(
    r"\b(?:add|create|make|put|save|set up|schedule|plan|remind|note|track|turn|book|block)\b", re.I
)
_CHANGE = re.compile(
    r"\b(?:move|push|reschedul\w+|postpon\w+|delay|bring|finish\w*|done|complet\w+|mark|check|tick"
    r"|chang\w+|renam\w+|set|make|prioriti[sz]\w*|cancel|drop|did|updat\w+|edit|clear|reopen)\b",
    re.I,
)
_YES = re.compile(
    r"^\W*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|do (?:it|that|so)|go ahead|please do|sounds good)\b",
    re.I,
)
_NOT = re.compile(r"\b(?:don'?t|do not|never|without)\b", re.I)


_NOT_THEIRS = re.compile(
    r"```.*?(?:```|\Z)|“[^”]*”|\"[^\"]*\"|^[ \t]*>.*$"
    # Everything below the head of a pasted email was written by someone else.
    r"|^[ \t]*(?:from|subject|sent|on .{4,80} wrote)[ \t]*:.*\Z",
    re.I | re.M | re.S,
)


def own(request: str) -> str:
    """What the person said themselves, without what they quoted or pasted."""
    return _NOT_THEIRS.sub(" ", request)


def asked(request: str, wording: re.Pattern[str]) -> bool:
    """Whether their own words name this. A bare "yes" is not enough."""
    words = own(request)
    return bool(wording.search(words)) and not _NOT.search(words)


def told(request: str, wording: re.Pattern[str]) -> bool:
    """Whether the person's own words asked for this, and not only for something like it."""
    words = own(request)
    return bool(wording.search(words) or _YES.search(words)) and not _NOT.search(words)


def local(when: datetime) -> datetime:
    return when.astimezone(ZoneInfo(get_settings().user_timezone))


def moment(value: object, name: str) -> datetime:
    """What a model gives as a time. Without a zone it means the person's own clock, because
    that is the clock they were talking about."""
    try:
        parsed = datetime.fromisoformat(deadline(str(value)).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ServiceError(
            f"{name} must be a day such as “tomorrow” or 2027-01-04, or an ISO time."
        ) from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=ZoneInfo(get_settings().user_timezone))
    return parsed


def said(when: datetime) -> str:
    at = local(when)
    day = f"{at:%A}, {at:%B} {at.day}"
    return day if (at.hour, at.minute) == (23, 59) else f"{day} at {at:%-I:%M %p}"


def _several(arguments: Args, key: str, single: str) -> list[Args]:
    """One change given directly, several as a list. Both are one call."""
    rows = arguments.get(key)
    items = [dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if arguments.get(single):
        items.insert(0, {k: v for k, v in arguments.items() if k not in (key, "told")})
    if not items:
        raise ServiceError(f"Give at least one {single}.")
    if len(items) > MOST:
        raise ServiceError(f"At most {MOST} at once.")
    return items


def _shown(items: list[Args], key: str, asked: bool) -> Args:
    """What is kept, and shown if it needs approval: one change is not dressed as a list."""
    ready: Args = dict(items[0]) if len(items) == 1 else {key: items}
    # Never from the model: whether they asked is decided by what was really said.
    ready.pop("told", None)
    return {**ready, "told": True} if asked else ready


def _changes(arguments: Args) -> list[Args]:
    return cast(list[Args], arguments.get("changes") or [arguments])


def _priority(value: object) -> TaskPriority:
    word = str(value or "medium").lower()
    return TaskPriority({"normal": "medium"}.get(word, word))


# -- adding ---------------------------------------------------------------------------


async def _prepare_create(ctx: ToolContext, arguments: Args) -> Args:
    items = _several(arguments, "tasks", "title")
    for item in items:
        item["title"] = str(item.get("title") or "").strip()
        if not item["title"]:
            raise ServiceError("A task needs a title.")
        if item.get("deadline"):
            item["deadline"] = moment(item["deadline"], "deadline").isoformat()
    return _shown(items, "tasks", told(ctx.request, _ADD))


async def _create(ctx: ToolContext, arguments: Args) -> Args:
    already = {
        " ".join(task.title.casefold().split()): task
        for task in await task_service.list_tasks(ctx.session, ctx.user_id)
    }
    made: list[TaskRead] = []
    there: list[TaskRead] = []
    for item in _several(arguments, "tasks", "title"):
        same = " ".join(str(item["title"]).casefold().split())
        if same in already:
            there.append(already[same])
            continue
        raw = item.get("project_id")
        try:
            project = uuid.UUID(str(raw)) if raw else ctx.project_id
        except ValueError as exc:
            raise ServiceError("project_id is not a valid id.") from exc
        task = await task_service.create_task(
            ctx.session,
            ctx.user_id,
            TaskCreate(
                title=str(item["title"]),
                description=str(item.get("description") or ""),
                priority=_priority(item.get("priority")),
                deadline=moment(item["deadline"], "deadline") if item.get("deadline") else None,
                category=str(item.get("category") or "general"),
                project_id=project,
            ),
        )
        already[same] = task
        made.append(task)
    if len(made) == 1:
        when = f", due {said(made[0].deadline)}" if made[0].deadline else ""
        words = f"“{made[0].title}” is in your planner{when}."
    else:
        words = f"{len(made)} tasks are in your planner." if made else ""
    if there:
        titles = ", ".join(f"“{task.title}”" for task in there[:3])
        words = f"{words} {titles} {'was' if len(there) == 1 else 'were'} already there.".strip()
    result: Args = {
        "tasks": [task.model_dump(mode="json") for task in made or there],
        "added": len(made),
        "say": words,
    }
    if len(made or there) == 1:
        result["task"] = cast(list[object], result["tasks"])[0]
    return result


def _describe_create(arguments: Args) -> str:
    items = cast(list[Args], arguments.get("tasks") or [arguments])
    if len(items) == 1:
        return f"Create the task {items[0].get('title', '')!r}"
    return f"Create {len(items)} tasks: " + "; ".join(str(i.get("title")) for i in items)


# -- changing -------------------------------------------------------------------------


async def _task_meant(ctx: ToolContext, wanted: str) -> TaskRead:
    tasks = await task_service.list_tasks(ctx.session, ctx.user_id, include_done=True)
    words = [w for w in re.findall(r"\w+", wanted.casefold()) if w not in {"the", "my", "task"}]
    found = [t for t in tasks if str(t.id) == wanted.strip()]
    found = found or [t for t in tasks if t.title.casefold() == wanted.strip().casefold()]
    found = found or [t for t in tasks if words and all(w in t.title.casefold() for w in words)]
    # Finished ones are only meant when nothing open fits, such as "reopen the essay".
    found = [t for t in found if t.status is not TaskStatus.DONE] or found
    if not found:
        raise ServiceError(f"No task matches “{wanted}”.")
    if len(found) > 1:
        raise ServiceError(
            f"{len(found)} tasks match “{wanted}”: {'; '.join(t.title for t in found[:5])}. "
            "Ask which one."
        )
    return found[0]


_FIELDS = ("status", "priority", "title", "description", "deadline")


async def _prepare_update(ctx: ToolContext, arguments: Args) -> Args:
    if arguments.get("task_id") and not arguments.get("task"):
        arguments = {**arguments, "task": arguments["task_id"]}
    changes: list[Args] = []
    for item in _several(arguments, "changes", "task"):
        task = await _task_meant(ctx, str(item.get("task") or item.get("task_id") or ""))
        change: Args = {k: item[k] for k in _FIELDS if item.get(k)}
        if "deadline" in change:
            change["deadline"] = moment(change["deadline"], "deadline").isoformat()
        elif item.get("deadline") == "":
            change["deadline"] = None
        if not change:
            raise ServiceError(f"Say what changes about “{task.title}”.")
        changes.append({"task_id": str(task.id), "task": task.title, **change})
    return _shown(changes, "changes", told(ctx.request, _CHANGE))


async def _update(ctx: ToolContext, arguments: Args) -> Args:
    after: list[TaskRead] = []
    for item in _changes(arguments):
        change = {k: item[k] for k in _FIELDS if k in item}
        if "priority" in change:
            change["priority"] = _priority(change["priority"])
        task = await task_service.update_task(
            ctx.session,
            ctx.user_id,
            uuid.UUID(str(item["task_id"])),
            TaskUpdate.model_validate(change),
        )
        if task is None:
            raise ServiceError(f"“{item.get('task')}” does not exist any more.")
        after.append(task)
    result: Args = {
        "tasks": [task.model_dump(mode="json") for task in after],
        "say": f"Done. {_describe_update(arguments, past=True)}.",
    }
    if len(after) == 1:
        result["task"] = cast(list[object], result["tasks"])[0]
    return result


def _describe_update(arguments: Args, *, past: bool = False) -> str:
    """Said aloud, so it names the tasks and never an id."""
    lines = []
    for item in _changes(arguments):
        name = f"“{item.get('task') or 'the task'}”"
        if item.get("status") == TaskStatus.DONE.value:
            lines.append(f"{name} is finished" if past else f"Mark {name} as done")
            continue
        parts = [
            f"{field} {item[field]!s}" for field in ("title", "status", "priority") if field in item
        ]
        if "deadline" in item:
            due = item["deadline"]
            parts.append(f"due {said(moment(due, 'deadline'))}" if due else "no deadline")
        if "description" in item:
            parts.append("new details")
        lines.append(f"{name}{' is now' if past else ':'} {', '.join(parts)}")
    return "; ".join(lines) if past else ("; ".join(lines) or "Update the task")


# -- calendar -------------------------------------------------------------------------


async def _prepare_event(ctx: ToolContext, arguments: Args) -> Args:
    start = moment(arguments.get("start_time") or "", "start_time")
    end = moment(arguments.get("end_time") or "", "end_time")
    event = {**arguments, "start_time": start.isoformat(), "end_time": end.isoformat()}
    return _shown([event], "events", told(ctx.request, _ADD))


async def _event(ctx: ToolContext, arguments: Args) -> Args:
    task = arguments.get("task_id")
    event = await calendar_service.create_event(
        ctx.session,
        ctx.user_id,
        CalendarEventCreate(
            title=str(arguments.get("title", "")).strip(),
            start_time=moment(arguments["start_time"], "start_time"),
            end_time=moment(arguments["end_time"], "end_time"),
            description=str(arguments.get("description", "")),
            task_id=uuid.UUID(str(task)) if task else None,
        ),
    )
    return {
        "event": event.model_dump(mode="json"),
        "say": f"“{event.title}” is in your planner for {said(event.start_time)}.",
    }


def _describe_event(arguments: Args) -> str:
    """The sentence on the approval card: what will exist if the user says yes."""
    title = arguments.get("title", "an event")
    try:
        start = local(moment(arguments.get("start_time"), "start_time"))
        end = local(moment(arguments.get("end_time"), "end_time"))
    except ServiceError:
        return f"Create the event {title!r}"
    return f"Create {title!r} on {start:%a %d %b %H:%M} - {end:%H:%M}"


# -- habits ---------------------------------------------------------------------------


async def _habits(ctx: ToolContext, _: Args) -> Args:
    state = await planner_service.get_state(ctx.session, ctx.user_id, days=7)
    today = planner_service.user_today()
    return {
        "habits": [
            {
                "name": habit.name,
                "target": f"{habit.target_count} {habit.unit}".strip(),
                "schedule": habit.schedule,
                "today": next((log.count for log in habit.logs if log.log_date == today), 0),
                "done_today": any(log.completed for log in habit.logs if log.log_date == today),
                "streak": habit.current_streak,
            }
            for habit in state.habits
            if not habit.archived
        ]
    }


_DID = re.compile(
    r"\bI(?:'ve| have)?\b(?! (?:want|need|should|might|will|could))|\bhabits?\b", re.I
)


async def _prepare_habit(ctx: ToolContext, arguments: Args) -> Args:
    name = str(arguments.get("name") or "").strip()
    if not name:
        raise ServiceError("Which habit?")
    asked = told(ctx.request, _ADD) or told(ctx.request, _CHANGE) or told(ctx.request, _DID)
    return _shown([{**arguments, "name": name}], "habits", asked)


async def _log_habit(ctx: ToolContext, arguments: Args) -> Args:
    day = arguments.get("date")
    amount, more = arguments.get("count"), arguments.get("add")
    log = await planner_service.log_habit_by_name(
        ctx.session,
        ctx.user_id,
        str(arguments["name"]),
        count=int(str(amount)) if amount is not None else None,
        increment=int(str(more)) if more is not None else None,
        completed=False if arguments.get("undo") else None,
        log_date=local(moment(day, "date")).date() if day else None,
    )
    if log is None:
        raise ServiceError(f"There is no habit called “{arguments['name']}”. Offer to add it.")
    done = "done" if log.completed else "not done yet"
    return {
        "habit": arguments["name"],
        "count": log.count,
        "say": f"“{arguments['name']}”: {log.count} for {log.log_date:%A}, {done}.",
    }


async def _create_habit(ctx: ToolContext, arguments: Args) -> Args:
    state = await planner_service.get_state(ctx.session, ctx.user_id, days=1)
    wanted = str(arguments["name"]).casefold()
    if any(h.name.casefold() == wanted and not h.archived for h in state.habits):
        return {"say": f"“{arguments['name']}” is already one of your habits."}
    habit = await planner_service.create_habit(
        ctx.session,
        ctx.user_id,
        PlannerHabitCreate.model_validate(
            {
                "name": arguments["name"],
                "unit": arguments.get("unit") or "",
                "target_count": arguments.get("target") or 1,
                "schedule": arguments.get("schedule") or "daily",
                "sort_order": len(state.habits),
            }
        ),
    )
    return {"habit": habit.name, "say": f"“{habit.name}” is in your habits, {habit.schedule}."}


# -- the tools ------------------------------------------------------------------------


def _text(description: str, **extra: object) -> dict[str, object]:
    return {"type": "string", "description": description, **extra}


_WHEN = "“tomorrow”, a weekday, 2027-01-04, or 2027-01-04T17:00. Local time, no zone."
_PRIORITY = _text("How urgent.", enum=[priority.value for priority in TaskPriority])
_NEW: dict[str, Any] = {
    "title": _text("Short imperative title."),
    "description": _text("Optional detail."),
    "priority": _PRIORITY,
    "deadline": _text(_WHEN),
    "category": _text("Such as school, project, personal or habit."),
    "project_id": _text("Project this task belongs to."),
}
_CHANGED: dict[str, Any] = {
    "task": _text("Words from its title, or its id."),
    "status": _text("New status.", enum=[status.value for status in TaskStatus]),
    "priority": _PRIORITY,
    "deadline": _text(_WHEN + " Empty removes it."),
    "title": _text("New title."),
    "description": _text("New detail."),
}


def _asks(arguments: Args) -> bool:
    return not arguments.get("told")


TASK_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="habits.list",
        description="The user's habits, today's count for each, and streaks.",
        parameters={"type": "object", "properties": {}},
        handler=_habits,
    ),
    Tool(
        name="habits.log",
        description="Record a habit for today, such as “I went to the gym” or “two more glasses "
        "of water”. Without a number it counts as done.",
        parameters={
            "type": "object",
            "properties": {
                "name": _text("The habit's name, from habits.list if unsure."),
                "count": {"type": "integer", "description": "The day's total."},
                "add": {"type": "integer", "description": "How many more."},
                "date": _text("Another day, such as 2027-01-04."),
                "undo": {"type": "boolean", "description": "It was not done after all."},
            },
            "required": ["name"],
        },
        handler=_log_habit,
        side_effect=True,
        prepare=_prepare_habit,
        asks_when=_asks,
        summarise=lambda a: f"Record the habit {a.get('name')!r}",
    ),
    Tool(
        name="habits.create",
        description="Add a habit to track.",
        parameters={
            "type": "object",
            "properties": {
                "name": _text("Short name."),
                "target": {"type": "integer", "description": "How many a day, usually 1."},
                "unit": _text("Such as glasses or pages."),
                "schedule": _text("How often.", enum=list(get_args(HabitSchedule))),
            },
            "required": ["name"],
        },
        handler=_create_habit,
        side_effect=True,
        prepare=_prepare_habit,
        asks_when=_asks,
        summarise=lambda a: f"Add the habit {a.get('name')!r}",
    ),
    Tool(
        name="tasks.create",
        description="Add tasks to the user's planner. Give all of them in one call. One with "
        "the same title that is already open is not added again.",
        parameters={
            "type": "object",
            "properties": {
                **_NEW,
                "tasks": {
                    "type": "array",
                    "description": "For more than one.",
                    "items": {"type": "object", "properties": _NEW, "required": ["title"]},
                },
            },
        },
        handler=_create,
        side_effect=True,
        prepare=_prepare_create,
        asks_when=_asks,
        summarise=_describe_create,
    ),
    Tool(
        name="tasks.update",
        description="Finish, move, rename or reprioritise tasks in the user's planner. Give all "
        "changes in one call. Tasks inside a plan that has not started change with plans.revise.",
        parameters={
            "type": "object",
            "properties": {
                **_CHANGED,
                "changes": {
                    "type": "array",
                    "description": "For more than one.",
                    "items": {"type": "object", "properties": _CHANGED, "required": ["task"]},
                },
            },
        },
        handler=_update,
        side_effect=True,
        prepare=_prepare_update,
        asks_when=_asks,
        summarise=_describe_update,
    ),
    Tool(
        name="calendar.create",
        description="Put an event or a time block for a task on the user's planner calendar.",
        parameters={
            "type": "object",
            "properties": {
                "title": _text("What the block is for."),
                "start_time": _text("Local start, such as 2027-01-04T17:00."),
                "end_time": _text("Local end."),
                "description": _text("Optional detail."),
                "task_id": _text("Task this block is for."),
            },
            "required": ["title", "start_time", "end_time"],
        },
        handler=_event,
        side_effect=True,
        prepare=_prepare_event,
        asks_when=_asks,
        summarise=_describe_event,
    ),
)
