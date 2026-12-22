"""Workspaces, plans, jobs, the engineering tools already installed, and Ray's own repair.

Looking and stopping never ask. Starting work that spends an allowance, or that changes
anything outside Ray, is shown first.
"""

import asyncio
import contextlib
import re
import uuid
from datetime import datetime
from typing import Any, cast
from zoneinfo import ZoneInfo

from ray.config import get_settings
from ray.core import engineering, night, plans, situation
from ray.core.jobs import get_runner
from ray.domain.work import FINISHED, JobAction, JobKind
from ray.integrations import inventory, itself, mesh
from ray.integrations.codevisor import HARNESSES, Codevisor
from ray.integrations.firstmate import SESSION, FirstMate
from ray.llm.catalog import label_for
from ray.schemas import WorkspaceWrite
from ray.services import job_service, policy_service, space_service, workspace_service
from ray.services.errors import ServiceError
from ray.services.job_service import Here
from ray.tools.manager import Tool, ToolContext
from ray.tools.provider_tools import job_choices, named_provider, not_twice, start_job, who
from ray.tools.task_tools import told

Args = dict[str, object]
LOOK_SECONDS = 20
OPENING_LOOKS = 15


def _text(arguments: Args, key: str, *, need: bool = False) -> str:
    value = str(arguments.get(key) or "").strip()
    if need and not value:
        raise ServiceError(f"{key} is required.")
    return value


# -- jobs ---------------------------------------------------------------------


_SAYS = re.compile(
    r"\b(?:tell|answer|reply to|ask|let|have)\s+"
    r"(?:firstmate|them|it|both|the\s+(?:agents?|workers?))\b"
    r"|\b(?:continue|carry on|keep going|go on|relaunch|restart|retry|try again|switch)\b"
    r"|\buse\s+[\w ]{2,30}\s+instead\b",
    re.IGNORECASE,
)


async def _prepare_reply(ctx: ToolContext, arguments: Args) -> Args:
    job = await job_service.find(
        ctx.session, ctx.user_id, _text(arguments, "job"),
        lambda job: job.external_system == "firstmate", here=_here(ctx),
    )  # fmt: skip
    ready: Args = {
        "job": str(job.id),
        "title": job.title,
        "message": _text(arguments, "message", need=True)[:2_000],
    }
    # Something read elsewhere must not give workers orders in the person's name.
    # And going on with work they paused is theirs to approve, however it is asked for.
    if job.state == "paused" or not told(ctx.request, _SAYS):
        return ready
    return {**ready, "told": True}


async def _reply(ctx: ToolContext, arguments: Args) -> Args:
    job = await job_service.get(
        ctx.session, uuid.UUID(_text(arguments, "job", need=True)), ctx.user_id
    )
    await engineering.tell(job.id, _text(arguments, "message", need=True))
    if job.state in ("needs_you", "paused", "interrupted"):
        # No new request: following it again reads what comes of this.
        await get_runner().act(ctx.user_id, job.id, "resume")
    return {
        "job": str(job.id),
        "title": job.title,
        "say": "FirstMate has the message. Whether anybody acts on it shows in jobs.list.",
    }


def _here(ctx: ToolContext) -> Here:
    return Here(ctx.conversation_id, ctx.workspace_id)


async def _look(job_id: uuid.UUID) -> str:
    """Read outside work again now. What was seen before still stands if that fails."""
    try:
        async with asyncio.timeout(LOOK_SECONDS):
            await engineering.look(job_id)
    except (ServiceError, TimeoutError) as exc:
        return f"It could not be checked just now ({exc or 'no answer'}). This is from before."
    return ""


async def _jobs(ctx: ToolContext, arguments: Args) -> Args:
    if arguments.get("job"):
        job = await job_service.find(
            ctx.session, ctx.user_id, _text(arguments, "job"), here=_here(ctx)
        )
        stale = await _look(job.id)
        job = await job_service.get(ctx.session, job.id)
        read = job_service.to_read(job)
        kept = {"id", "title", "kind", "stage", "standing", "branch", "result", "error", "actions"}
        return {
            "job": read.model_dump(mode="json", include=kept),
            "workers": [vars(worker) for worker in job_service.workers(job)],
            **({} if job.result else {"came_back_so_far": job_service.found(job)}),
            "evidence": {
                k: v for k, v in job.evidence.items() if k in ("checks", "files", "pull_requests")
            },
            **({"note": stale} if stale else {}),
            **({"firstmate_says": said} if (said := job.evidence.get("said")) else {}),
        }
    jobs = [j for j in await job_service.recent(ctx.session, ctx.user_id, limit=15)]
    here = {job.id for job in _here(ctx).nearest(jobs)}
    outside = [j.id for j in jobs if j.external_system and j.state not in FINISHED]
    await asyncio.gather(*(_look(job_id) for job_id in outside[:3]))
    jobs = [await job_service.get(ctx.session, job.id) for job in jobs]
    return {
        "jobs": [
            {
                "id": str(job.id),
                "title": job.title,
                "kind": job.kind,
                "stage": job_service.stage(job),
                "standing": job_service.standing(job),
                "by": job.route.get("provider") or job.external_system,
                "branch": job.branch,
                "in_this_conversation": job.id in here,
                "can": job_service.actions(job),
            }
            for job in jobs
        ]
    }


async def _prepare_control(ctx: ToolContext, arguments: Args) -> Args:
    job = await job_service.find(ctx.session, ctx.user_id, _text(arguments, "job"), here=_here(ctx))
    return {**arguments, "job": str(job.id), "title": job.title}


async def _control(ctx: ToolContext, arguments: Args) -> Args:
    action = _text(arguments, "action", need=True)
    if action not in ("pause", "resume", "cancel"):
        raise ServiceError("action must be pause, resume or cancel.")
    job = await job_service.find(ctx.session, ctx.user_id, _text(arguments, "job"), here=_here(ctx))
    await get_runner().act(ctx.user_id, job.id, cast(JobAction, action))
    # Resuming only queues it, so say what it is now and not what was asked for.
    job = await job_service.get(ctx.session, job.id)
    return {
        "job": str(job.id),
        "title": job.title,
        "asked": action,
        "stage": job_service.stage(job),
        "standing": job_service.standing(job),
    }


# -- workspaces ---------------------------------------------------------------


async def _workspaces(ctx: ToolContext, _: Args) -> Args:
    spaces = await space_service.listed(ctx.session, ctx.user_id)
    return {
        "workspaces": [space.model_dump(mode="json") for space in spaces],
        "current": str(ctx.workspace_id or ""),
    }


async def _save_workspace(ctx: ToolContext, arguments: Args) -> Args:
    name = _text(arguments, "name", need=True)
    spaces = await space_service.listed(ctx.session, ctx.user_id)
    known = next((s for s in spaces if s.slug == space_service.slug_for(name)), None)
    # Only what was said changes. The rest stays as it was.
    fields = known.model_dump(include=set(WorkspaceWrite.model_fields)) if known else {}
    said = {
        key: value
        for key, value in arguments.items()
        if key in WorkspaceWrite.model_fields and value not in (None, "")
    }
    space = await space_service.write(
        ctx.session, ctx.user_id, WorkspaceWrite.model_validate({**fields, **said, "name": name})
    )
    return {"workspace": space.model_dump(mode="json")}


def _workspace_summary(arguments: Args) -> str:
    chosen = arguments.get("preferences")
    wanted = chosen if isinstance(chosen, dict) else {}
    said = ", ".join(f"{key} {value}" for key, value in wanted.items() if value)
    return f"Always use {said} in the workspace {arguments.get('name')}."


async def _open_workspace(ctx: ToolContext, arguments: Args) -> Args:
    if ctx.conversation_id is None:
        raise ServiceError("There is no conversation to move.")
    wanted = space_service.slug_for(_text(arguments, "name", need=True))
    spaces = await space_service.listed(ctx.session, ctx.user_id)
    space = next((s for s in spaces if s.slug == wanted), None)
    if space is None:
        raise ServiceError(f"There is: {', '.join(s.name for s in spaces)}.")
    await space_service.move(ctx.session, ctx.user_id, ctx.conversation_id, space)
    return {"workspace": space.name}


# -- plans --------------------------------------------------------------------


async def _save_plan(ctx: ToolContext, arguments: Args) -> Args:
    replaces = _text(arguments, "replaces")
    plan = await asyncio.to_thread(
        plans.parse, {k: v for k, v in arguments.items() if k != "replaces"}
    )
    if lost := plans.lost_date(plan, ctx.request):
        raise ServiceError(f"The user said “{lost}”. Put it in that task's due, then save again.")
    return await plans.save(
        ctx.session,
        ctx.user_id,
        plan,
        request=ctx.request,
        conversation_id=ctx.conversation_id,
        workspace_id=ctx.workspace_id,
        replaces=replaces,
        here=_here(ctx),
    )


async def _show_plan(ctx: ToolContext, arguments: Args) -> Args:
    return await plans.show(ctx.session, ctx.user_id, _text(arguments, "plan"), _here(ctx))


async def _approve_plan(ctx: ToolContext, arguments: Args) -> Args:
    return await plans.approve(ctx.session, ctx.user_id, _text(arguments, "plan"), _here(ctx))


def _task_meant(tasks: list[dict[str, Any]], said: str) -> dict[str, Any]:
    """The one task of a plan that these words name, by its key or its title."""
    key = said.casefold()
    words = [w for w in re.findall(r"[a-z0-9]+", key) if w not in {"the", "my", "task"}]
    found = (
        [t for t in tasks if key == t["key"]]
        or [t for t in tasks if key in t["title"].casefold()]
        or [t for t in tasks if words and all(w in t["title"].casefold() for w in words)]
    )
    if not found:
        raise ServiceError(f"No task in that plan matches “{key}”.")
    if len(found) > 1:
        titles = "; ".join(t["title"] for t in found[:5])
        raise ServiceError(f"{len(found)} tasks match “{key}”: {titles}. Which one?")
    return found[0]


_CHANGEABLE = ("due", "title", "priority", "detail", "owner", "project", "depends_on")


async def _revise_plan(ctx: ToolContext, arguments: Args) -> Args:
    """Every change that was asked for, kept together as one new version."""
    saved = await plans.show(ctx.session, ctx.user_id, _text(arguments, "plan"), _here(ctx))
    tasks = cast(list[dict[str, Any]], saved["tasks"])
    several = arguments.get("changes")
    changes = [c for c in several if isinstance(c, dict)] if isinstance(several, list) else []
    if arguments.get("task"):
        own = plans.plain_names(arguments)
        changes.append({k: own[k] for k in ("task", *_CHANGEABLE) if k in own})
    new = arguments.get("add")
    added = [t for t in new if isinstance(t, dict)] if isinstance(new, list) else []
    for change in changes:
        task = _task_meant(tasks, _text(change, "task", need=True))
        if change.get("remove"):
            tasks.remove(task)
            continue
        what = plans.plain_names({k: v for k, v in change.items() if k != "task"})
        if unknown := set(what) - set(_CHANGEABLE) - {"remove"}:
            raise ServiceError(f"A plan's task has no {', '.join(sorted(unknown))}.")
        what.pop("remove", None)
        if not what:
            raise ServiceError(f"Say what changes about “{task['title']}”.")
        task.update(what)
    said = {
        key: arguments[key]
        for key in ("goals", "constraints", "decisions", "questions")
        if arguments.get(key)
    }
    if not changes and not added and not said:
        raise ServiceError("Say what changes: a task's due date, title or priority, or a new task.")
    return await _save_plan(
        ctx, {**saved, **said, "tasks": [*tasks, *added], "replaces": saved["plan"]}
    )


async def _prepare_plan(ctx: ToolContext, arguments: Args) -> Args:
    job = await job_service.find_plan(
        ctx.session, ctx.user_id, _text(arguments, "plan"), _here(ctx)
    )
    if job.contract.get("started"):
        raise ServiceError("That plan has already been started.")
    if missing := plans.unplaced(job.contract):
        raise ServiceError("Before it can start: " + " ".join(missing))
    return {
        "plan": str(job.id),
        "title": job.title,
        "version": job.contract.get("version", 1),
        "tasks": [
            f"{task['title']} ({_OWNERS[task['owner']]}"
            + (f", in {task['project']}" if task["project"] else "")
            + (f", due {datetime.fromisoformat(task['due']):%b %-d}" if task.get("due") else "")
            + ")"
            for task in job.contract["tasks"]
        ],
    }


_OWNERS = {"you": "on your task list", "firstmate": "FirstMate", "worker": "a coding provider"}


async def _start_plan(ctx: ToolContext, arguments: Args) -> Args:
    plan_id = uuid.UUID(_text(arguments, "plan", need=True))
    job = await job_service.get(ctx.session, plan_id, ctx.user_id)
    if job.contract.get("version", 1) != arguments.get("version", 1):
        raise ServiceError("The plan was changed after this was shown to you. Start it again.")
    started = await plans.start(ctx.session, ctx.user_id, plan_id)
    get_runner().start(plan_id)
    made = cast(dict[str, str], started["started"])
    mine = sum(what.startswith("task:") for what in made.values())
    handed = len({what for what in made.values() if what.startswith("job:")})
    said = [f"{mine} of its tasks are now in your task list"] if mine else []
    if handed:
        said.append(f"{handed} piece{'s' if handed > 1 else ''} of work are queued for agents")
    return {
        "job": str(plan_id),
        "title": job.title,
        **started,
        "say": f"The plan is started: {' and '.join(said)}. Nobody has begun the work yet.",
    }


# -- FirstMate and Codevisor --------------------------------------------------


_SESSION = {
    "closed": "FirstMate is not open.",
    "idle": "FirstMate is open and idle. It is not working on anything.",
    "busy": "FirstMate itself is in the middle of a turn.",
    "typing": "FirstMate is open, and someone has typed something there without sending it.",
    "trust": f"FirstMate asks whether it may work in a folder. See: tmux attach -t {SESSION}",
    "asking": f"FirstMate has a question on its screen. See: tmux attach -t {SESSION}",
    "unclear": "FirstMate is open, but what it is doing could not be read.",
}


async def _engineering(ctx: ToolContext, _: Args) -> Args:
    """An open window is not a worker, so the two are never reported as one."""
    mate, visor = FirstMate(), Codevisor()
    ready, visible, session = await asyncio.gather(mate.ready(), visor.status(), mate.session())
    watching = session == "closed" and ready.receiving
    detail = "FirstMate is open in a window of its own." if watching else _SESSION[session]
    report: Args = {
        "firstmate": {
            "detail": detail if ready.installed else ready.detail,
            "session": "open elsewhere" if watching else session,
        },
        "codevisor": {"detail": visible.detail, "app_open": visible.running},
    }
    if ready.installed:
        fleet = await mate.workers()
        report["firstmate"] = {
            **cast(dict[str, object], report["firstmate"]),
            "workers_running": [task for task in fleet if task["state"] == "working"],
            "workers_not_running": [task for task in fleet if task["state"] != "working"],
        }
    if visible.running:
        report["codevisor_agents"] = await visor.agents()
    given = [
        job
        for job in await job_service.recent(ctx.session, ctx.user_id, unfinished=True)
        if job.external_system
    ]
    report["given_by_ray"] = [
        {
            "title": job.title,
            "stage": job_service.stage(job),
            "standing": job_service.standing(job),
        }
        for job in given
    ]
    return report


async def _project_place(name: str) -> dict[str, str]:
    """The project's own folder and git remote, so that whoever gets the work needs no guess."""
    path = await asyncio.to_thread(workspace_service.find, name)
    remote = ""
    with contextlib.suppress(ServiceError):
        remote = (await workspace_service.git_output(path, "remote", "get-url", "origin")).strip()
    return {"project": path.name, "path": str(path), "remote": remote}


async def _prepare_delegate(ctx: ToolContext, arguments: Args) -> Args:
    to = _text(arguments, "to") or "firstmate"
    if to not in ("firstmate", "codevisor"):
        raise ServiceError("to must be firstmate or codevisor.")
    harness = provider = ""
    opens: dict[str, str] = {}
    if to == "firstmate":
        mate = FirstMate()
        there = await mate.ready()
        if not there.installed:
            raise ServiceError(there.detail)
        note = "FirstMate is open."
        if await mate.session() == "closed" and not there.receiving:
            opens = await _opening(ctx)
            on = label_for(opens["provider"])
            waiting = await mate.unfinished()
            note = f"FirstMate is not open, so Ray opens it in the background, on {on}." + (
                f" It then also goes on with {len(waiting)} unfinished tasks of its own."
                if waiting
                else ""
            )
    else:
        status = await Codevisor().status()
        if not status.running:
            raise ServiceError(status.detail)
        provider = named_provider(ctx.request, _text(arguments, "agent"))
        if not provider:
            route = (await policy_service.read(ctx.session, ctx.user_id)).routes.get("code")
            provider = route.provider if route else "codex_cli"
        harness = HARNESSES.get(provider, "")
        if not harness:
            raise ServiceError(f"Codevisor has no agent for {label_for(provider)}.")
        note = f"{label_for(provider)} does it, in a worktree of its own."
    project = _text(arguments, "project", need=to != "firstmate")
    if not project:  # A question for FirstMate itself.
        where = {"project": "", "path": "", "remote": ""}
    elif to == "firstmate":
        where = await _project_place(project)
    else:  # Codevisor has its own list of projects, and finds the name in it.
        where = {"project": project, "path": "", "remote": ""}
    title, task = _text(arguments, "title", need=True)[:120], _text(arguments, "task", need=True)
    context, used = await situation.for_worker(
        ctx.session, ctx.user_id, _here(ctx), task, project=where["project"], path=where["path"]
    )
    if used:
        note = f"{note} It also gets {' and '.join(used)} as background."
    elif await mesh.shared(where["project"], where["path"]):
        note = f"{note} The project is shared, so nothing from your notes or this talk goes along."
    ready: Args = {
        "to": to,
        "title": title,
        "project": where["project"],
        "project_path": where["path"],
        "remote": where["remote"],
        "task": task,
        "acceptance": arguments.get("acceptance") or [],
        "constraints": arguments.get("constraints") or [],
        "context": context,
        "open": opens,
        "request": ctx.request,
        "workspace_id": str(ctx.workspace_id) if ctx.workspace_id else "",
        "note": note,
        "provider": provider,
        "harness": harness,
    }
    return await not_twice(ctx, "engineering.delegate", cast(JobKind, to), ready)


async def _delegate(ctx: ToolContext, arguments: Args) -> Args:
    kind: JobKind = "codevisor" if arguments.get("to") == "codevisor" else "firstmate"
    return await start_job(ctx, kind, arguments)


async def _opening(ctx: ToolContext) -> dict[str, str]:
    """On which account, model and effort FirstMate is opened."""
    # It is opened in Claude Code, so a route to anything else keeps Claude's own defaults.
    route = (await policy_service.read(ctx.session, ctx.user_id)).routes.get("coordinate")
    if route is None or not route.provider.startswith("claude_"):
        return {"provider": "claude_cli", "model": "", "effort": ""}
    # The window is opened by a command line, which needs the exact name.
    decision = await plans.route_for(ctx.session, ctx.user_id, "coordinate")
    return {"provider": route.provider, "model": decision.model, "effort": decision.effort}


async def _prepare_firstmate(ctx: ToolContext, _: Args) -> Args:
    mate = FirstMate()
    session = await mate.session()
    if (await mate.ready()).receiving or session != "closed":
        raise ServiceError(
            f"{_SESSION.get(session, '')} It does not need starting. Give it the work with "
            "engineering.delegate; Ray hands it over and wakes it.".strip()
        )
    return {"unfinished": await mate.unfinished(), **await _opening(ctx)}


async def _start_firstmate(_: ToolContext, arguments: Args) -> Args:
    mate = FirstMate()
    await mate.start(
        model=_text(arguments, "model"),
        effort=_text(arguments, "effort"),
        provider=_text(arguments, "provider"),
    )
    for _look_again in range(OPENING_LOOKS):
        if (session := await mate.session()) not in ("closed", "unclear"):
            break
        await asyncio.sleep(1)
    return {
        "opened": session != "closed",
        "say": _SESSION[session],
        "see_it": f"tmux attach -t {SESSION}",
    }


def _firstmate_summary(arguments: Args) -> str:
    waiting = arguments.get("unfinished")
    also = (
        f" It will also go on with its {len(waiting)} unfinished tasks: {', '.join(waiting)}."
        if isinstance(waiting, list) and waiting
        else ""
    )
    on = label_for(_text(arguments, "provider") or "claude_cli")
    return f"Start FirstMate in the background, on {on}.{also}"


# -- Ray itself ---------------------------------------------------------------


async def _prepare_repair(ctx: ToolContext, arguments: Args) -> Args:
    await asyncio.to_thread(itself.repository)
    errors = await asyncio.to_thread(itself.recent_errors, workspace_service.own_secrets())
    title, task = _text(arguments, "title", need=True)[:120], _text(arguments, "task", need=True)
    context, _ = await situation.for_worker(
        ctx.session, ctx.user_id, _here(ctx), task, project=itself.NAME
    )
    ready: Args = {
        "project": itself.NAME,
        "title": title,
        "task": task,
        "context": context,
        "acceptance": arguments.get("acceptance") or [],
        "errors": errors if arguments.get("is_a_fault", True) else [],
        "base": await asyncio.to_thread(itself.revision),
        **await job_choices(
            ctx,
            "design" if arguments.get("difficult") else "repair",
            _text(arguments, "provider"),
        ),
    }
    return await not_twice(ctx, "ray.repair", "repair", ready)


async def _repair(ctx: ToolContext, arguments: Args) -> Args:
    return await start_job(ctx, "repair", arguments)


def _ready(job: Any) -> bool:
    checks = job.evidence.get("checks") or []
    passed = bool(checks) and all(check.get("ok") for check in checks)
    return job.kind == "repair" and job.state == "done" and passed


async def _prepare_activate(ctx: ToolContext, arguments: Args) -> Args:
    job = await job_service.find(ctx.session, ctx.user_id, _text(arguments, "job"), _ready)
    evidence = job.evidence
    commit = str(evidence.get("commit") or "")
    if job.kind != "repair" or job.state not in FINISHED or not commit:
        raise ServiceError("Only a finished change to Ray itself can be activated.")
    checks = evidence.get("checks") or []
    if not checks or not all(check.get("ok") for check in checks):
        raise ServiceError("Its checks did not all pass, so it cannot be activated from here.")
    if not await itself.can_follow(commit):
        raise ServiceError("Ray has changed since this was made. Have it made again.")
    files = evidence.get("files") or []
    return {
        "job": str(job.id),
        "title": job.title,
        "commit": commit,
        "files": files,
        "checks": [check.get("name") for check in checks],
        "touches": sensitive(files),
    }


_SENSITIVE = (
    ("the database", ("alembic/", "db/models", "db/session")),
    ("permissions and approvals", ("tools/manager", "tool_service", "api/deps", "sandbox")),
    ("sign-in and providers", ("llm/providers", "google_auth", "llm/catalog")),
    ("starting and recovery", ("scripts/", "desktop/")),
    ("dependencies", ("uv.lock", "pnpm-lock", "pyproject.toml", "package.json")),
)


def sensitive(files: list[str]) -> list[str]:
    """What deserves a closer look before it goes live."""
    return [
        name for name, parts in _SENSITIVE if any(part in file for file in files for part in parts)
    ]


async def _activate(ctx: ToolContext, arguments: Args) -> Args:
    commit = _text(arguments, "commit", need=True)
    if not await itself.can_follow(commit):
        raise ServiceError("Ray has changed since this was shown to you. Ask again.")
    itself.switch("activate", commit, "--job", _text(arguments, "job"))
    return {"restarting": True, "undo": "./scripts/ray-release rollback"}


def _activate_summary(arguments: Args) -> str:
    touches = cast(list[str], arguments.get("touches") or [])
    closer = f" It touches {', '.join(touches)}." if touches else ""
    return (
        f"Restart Ray on the tested change “{arguments.get('title')}”.{closer} "
        "The database is backed up first, and Ray returns to this version if it is not healthy."
    )


async def _prepare_rollback(_: ToolContext, __: Args) -> Args:
    release = await asyncio.to_thread(itself.release)
    if release.phase != "active":
        raise ServiceError("There is no activated change to undo.")
    return {"commit": release.revision}


async def _rollback(_: ToolContext, __: Args) -> Args:
    itself.switch("rollback")
    return {"restarting": True}


# -- unattended work ----------------------------------------------------------


async def _night(ctx: ToolContext, _: Args) -> Args:
    ahead = await night.preview(ctx.session, ctx.user_id)
    done = await night.report(ctx.session, ctx.user_id)
    policy = await policy_service.read(ctx.session, ctx.user_id)
    return {
        "automatic": policy.night.enabled and not policy.night.paused,
        "waiting": ahead.waiting,
        "now": ahead.text,
        "last_seven_days": done.text,
    }


async def _prepare_night_task(_: ToolContext, arguments: Args) -> Args:
    project = await asyncio.to_thread(
        workspace_service.find, _text(arguments, "project", need=True)
    )
    return {
        "project": project.name,
        "title": _text(arguments, "title", need=True)[:120],
        "task": _text(arguments, "task", need=True),
        "checks": arguments.get("checks") or [],
        "paths": arguments.get("paths") or [],
    }


async def _night_task(ctx: ToolContext, arguments: Args) -> Args:
    # This runs only after the person approved exactly this task.
    job, new = await night.enqueue(
        ctx.session,
        ctx.user_id,
        title=_text(arguments, "title", need=True),
        request=_text(arguments, "task", need=True),
        project=_text(arguments, "project", need=True),
        approved=True,
        checks=cast(list[str], arguments.get("checks") or []),
        paths=cast(list[str], arguments.get("paths") or []),
        conversation_id=ctx.conversation_id,
        workspace_id=ctx.workspace_id,
    )
    return {"queued": job.title, "new": new}


async def _prepare_night_run(ctx: ToolContext, arguments: Args) -> Args:
    until = datetime.fromisoformat(_text(arguments, "until", need=True).replace("Z", "+00:00"))
    if until.tzinfo is None:
        until = until.replace(tzinfo=ZoneInfo(get_settings().user_timezone))
    ahead = await night.preview(ctx.session, ctx.user_id)
    if ahead.task is None:
        raise ServiceError("No approved task is waiting.")
    return {"job": str(ahead.task.id), "title": ahead.task.title, "until": until.isoformat()}


async def _night_run(ctx: ToolContext, arguments: Args) -> Args:
    job = await night.start_now(
        ctx.session,
        ctx.user_id,
        until=datetime.fromisoformat(_text(arguments, "until", need=True)),
        job_id=uuid.UUID(_text(arguments, "job", need=True)),
    )
    return {"job": str(job.id), "title": job.title, "state": "running"}


# -- what else is installed ---------------------------------------------------


async def _inventory(_: ToolContext, arguments: Args) -> Args:
    return await asyncio.to_thread(inventory.find, _text(arguments, "query"))


# -- the tools ----------------------------------------------------------------

_STRING = {"type": "string"}
_LIST = {"type": "array", "items": _STRING}


def _schema(*required: str, **properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


def _about(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, **extra}


_TASK = _schema(
    "key",
    "title",
    "owner",
    key=_about("Short, lower case, such as api or tests."),
    title=_STRING,
    detail=_about("Everything whoever does it needs to know."),
    owner=_about(
        "you: the user does it. firstmate: engineering that needs several workers or a pull "
        "request. worker: one contained change by one coding provider.",
        enum=["you", "firstmate", "worker"],
    ),
    priority=_about("Normal unless specified.", enum=["high", "normal", "low"]),
    due=_about(
        "The date and time it must be done by, in ISO form, whenever the user gave one, "
        "as in 'by Friday'. 23:59 when only a day was said."
    ),
    project=_about("The project folder. Needed for firstmate and worker."),
    provider=_about("Only if the user named one."),
    depends_on={**_LIST, "description": "Keys of the tasks that must be done first."},
    acceptance={**_LIST, "description": "What must be true when it is done."},
)

_PLAN = _about("Plan id or title. Omit for the plan this conversation is about.")

WORK_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="jobs.reply",
        description="Tell FirstMate something about work it already has: an answer to its "
        "question, a decision, or to go on another way. Never start the same work again.",
        parameters=_schema(
            "message",
            job=_about("Words from its title. Omit for the one discussed here."),
            message=_about("What the user decided or wants, standing on its own."),
        ),
        handler=_reply,
        prepare=_prepare_reply,
        side_effect=True,
        asks_when=lambda arguments: not arguments.get("told"),
        summarise=lambda a: f"Tell FirstMate about “{a.get('title')}”: {a.get('message')}",
        timeout_seconds=90,
    ),
    Tool(
        name="jobs.list",
        description="Background work, checked with FirstMate and Codevisor right now: what is "
        "really running, waiting or finished, and which worker does what. Name one job to get "
        "its workers, result, changed files and checks.",
        parameters=_schema(
            job=_about("An id, words from its title, or 'it' for the one discussed here.")
        ),
        handler=_jobs,
        timeout_seconds=90,
    ),
    Tool(
        name="jobs.control",
        description="Pause, resume or cancel background work when the user says so. Its files "
        "are always kept.",
        parameters=_schema(
            "action",
            job=_about("An id, or words from its title. Empty if only one is unfinished."),
            action=_about("", enum=["pause", "resume", "cancel"]),
        ),
        handler=_control,
        prepare=_prepare_control,
        side_effect=True,
        # Stopping never asks. Going on spends an allowance again.
        asks_when=lambda args: args.get("action") == "resume",
        summarise=lambda args: f"Go on with “{args.get('title')}”.",
        timeout_seconds=120,
    ),
    Tool(
        name="workspaces.list",
        description="The user's workspaces and which one this conversation is in.",
        parameters=_schema(),
        handler=_workspaces,
    ),
    Tool(
        name="workspaces.save",
        description="Make a workspace, or change one by its name, when the user asks for it.",
        parameters=_schema(
            "name",
            name=_STRING,
            kind=_about("", enum=["general", "project", "study", "career", "research", "planning"]),
            aliases={**_LIST, "description": "Other names the user says for it."},
            project=_about("A project folder that belongs to it."),
            note_folders={**_LIST, "description": "Note folders it may use."},
            guidance=_about("Lasting instructions for work in it."),
            preferences={
                "type": "object",
                "description": "provider, model and effort to use there.",
                "properties": {"provider": _STRING, "model": _STRING, "effort": _STRING},
            },
        ),
        handler=_save_workspace,
        side_effect=True,
        # Which account and effort a workspace uses decides what is spent.
        asks_when=lambda args: bool(args.get("preferences")),
        summarise=_workspace_summary,
    ),
    Tool(
        name="workspaces.open",
        description="Move this conversation to a workspace.",
        parameters=_schema("name", name=_STRING),
        handler=_open_workspace,
    ),
    Tool(
        name="plans.save",
        description="Keep a plan made from what the user said. It starts nothing. To revise "
        "one, send all of it again with replaces.",
        parameters=_schema(
            "title",
            "tasks",
            title=_STRING,
            goals=_LIST,
            constraints=_LIST,
            decisions={**_LIST, "description": "What the user has already decided."},
            questions={**_LIST, "description": "What only the user can answer."},
            tasks={"type": "array", "items": _TASK},
            replaces=_about("The plan this is a new version of."),
        ),
        handler=_save_plan,
    ),
    Tool(
        name="plans.show",
        description="Show a plan, its current status, tasks and deadlines.",
        parameters=_schema(plan=_PLAN),
        handler=_show_plan,
    ),
    Tool(
        name="plans.revise",
        description="Change an unstarted plan: any number of its tasks at once, new tasks, or "
        "its goals and decisions. Everything not mentioned stays as it is. All of it becomes "
        "one new version of the same plan, so make one call with every change.",
        parameters=_schema(
            plan=_PLAN,
            changes={
                "type": "array",
                "items": _schema(
                    "task",
                    task=_about("Task key or part of its title."),
                    title=_STRING,
                    due=_about("ISO date or time, or 'tomorrow'. Empty clears it."),
                    priority=_about("", enum=["high", "normal", "low"]),
                    detail=_STRING,
                    owner=_about("", enum=["you", "firstmate", "worker"]),
                    project=_STRING,
                    depends_on=_LIST,
                    remove={"type": "boolean"},
                ),
            },
            add={"type": "array", "items": _TASK, "description": "New tasks."},
            goals=_LIST,
            constraints=_LIST,
            decisions=_LIST,
            questions=_LIST,
        ),
        handler=_revise_plan,
    ),
    Tool(
        name="plans.approve",
        description="Mark a plan approved when explicitly asked. Starts nothing.",
        parameters=_schema(plan=_PLAN),
        handler=_approve_plan,
    ),
    Tool(
        name="plans.start",
        description="Carry out a saved plan, once the user wants it done rather than "
        "discussed. Asks the user first.",
        parameters=_schema(plan=_PLAN),
        handler=_start_plan,
        prepare=_prepare_plan,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=lambda args: (
            f"Start “{args.get('title')}”: " + "; ".join(cast(list[str], args.get("tasks") or []))
        ),
    ),
    Tool(
        name="engineering.status",
        description="Whether FirstMate and Codevisor are open, and which of their workers are "
        "really running. An open window is not a running worker.",
        parameters=_schema(),
        handler=_engineering,
        timeout_seconds=120,
    ),
    Tool(
        name="engineering.delegate",
        description="Give engineering work to FirstMate, which coordinates several coding "
        "workers and opens pull requests, or to an agent in Codevisor if the user names it. "
        "Also passes a question on to FirstMate when the user wants to ask it something: then "
        "leave project out. Asks the user first.",
        parameters=_schema(
            "title",
            "task",
            title=_STRING,
            project=_about("Leave it out only for a question to FirstMate itself."),
            task=_about("What to do, complete enough to stand on its own."),
            acceptance=_LIST,
            constraints=_LIST,
            to=_about("", enum=["firstmate", "codevisor"]),
            agent=_about("For Codevisor, the provider that the user named, if any."),
        ),
        handler=_delegate,
        prepare=_prepare_delegate,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=lambda args: (
            (
                f"Give {'Codevisor' if args.get('to') == 'codevisor' else 'FirstMate'} this work "
                f"in {args['project']}: "
                if args.get("project")
                else "Ask FirstMate: "
            )
            + f"{str(args.get('task')).rstrip('.')}. {args.get('note')}"
        ),
        timeout_seconds=90,
    ),
    Tool(
        name="engineering.start_firstmate",
        description="Start FirstMate when work is waiting for it. Asks the user first.",
        parameters=_schema(),
        handler=_start_firstmate,
        prepare=_prepare_firstmate,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=_firstmate_summary,
        timeout_seconds=90,
    ),
    Tool(
        name="ray.repair",
        description="Have a coding provider fix or extend Ray itself, in a separate copy of "
        "its code, with tests. The running Ray does not change. Use it when the user wants "
        "something about you fixed, added or improved. Asks the user first.",
        parameters=_schema(
            "title",
            "task",
            title=_about("A few words naming the change."),
            task=_about(
                "What happens, what should happen, and how to see it. Say what you know and "
                "what you only suspect."
            ),
            acceptance={**_LIST, "description": "What must be true when it is done."},
            is_a_fault={"type": "boolean", "description": "False for a new ability."},
            difficult={"type": "boolean", "description": "Needs real design or hard debugging."},
            provider=_about("Only if the user named one."),
        ),
        handler=_repair,
        prepare=_prepare_repair,
        side_effect=True,
        # It ends in a branch that is not live. Going live is ray.activate.
        summarise=lambda args: (
            f"Let {who(args)} work on Ray in a separate copy: {args.get('task')}"
        ),
    ),
    Tool(
        name="ray.activate",
        description="Restart Ray on a finished, tested change to itself. Asks the user first.",
        parameters=_schema(job=_about("The finished job, by id or words from its title.")),
        handler=_activate,
        prepare=_prepare_activate,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=_activate_summary,
    ),
    Tool(
        name="ray.rollback",
        description="Return to the version of Ray before the last activated change. Asks the "
        "user first.",
        parameters=_schema(),
        handler=_rollback,
        prepare=_prepare_rollback,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=lambda _: "Restart Ray on the version before the last change.",
    ),
    Tool(
        name="night.status",
        description="Unattended work: what is waiting, whether it could run now on the real "
        "allowance, and what was finished.",
        parameters=_schema(),
        handler=_night,
        timeout_seconds=90,
    ),
    Tool(
        name="night.add",
        description="Put one task on the backlog for unattended work before an allowance "
        "resets. Asks the user first.",
        parameters=_schema(
            "title",
            "project",
            "task",
            title=_STRING,
            project=_STRING,
            task=_about("What to do, complete enough to stand on its own."),
            checks={**_LIST, "description": "Commands that must pass on the finished change."},
            paths={**_LIST, "description": "Patterns the change must stay within."},
        ),
        handler=_night_task,
        prepare=_prepare_night_task,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=lambda args: (
            f"Let this run unattended in {args.get('project')}, on a branch "
            f"of its own: {args.get('task')}"
        ),
    ),
    Tool(
        name="night.run",
        description="Start the next approved backlog task now and stop by a given time. Asks "
        "the user first.",
        parameters=_schema("until", until=_about("ISO 8601 time to stop by.")),
        handler=_night_run,
        prepare=_prepare_night_run,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=lambda args: (
            f"Work on “{args.get('title')}” unattended until {args.get('until')}"
        ),
        timeout_seconds=90,
    ),
    Tool(
        name="tools.inventory",
        description="Which tool servers and skills the user's AI apps have on this computer.",
        parameters=_schema(query=_about("Words to look for. Empty lists only names.")),
        handler=_inventory,
    ),
)
