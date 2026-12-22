"""The Founder Agent Mesh: looking never asks, and every write is shown word for word."""

import asyncio
import re
import unicodedata
from typing import Any

from ray.integrations import mesh
from ray.integrations.outside import untrusted
from ray.services import secret_scan, workspace_service
from ray.services.errors import ServiceError
from ray.tools.manager import Tool, ToolContext

Args = dict[str, object]

_KINDS = ("progress", "message", "contract", "decision")
# The states Mesh itself accepts each command in. A message goes on any task.
_FROM = {
    "start": ("Ready",),
    "msg": (),
    "blocked": ("In progress", "Blocked"),
    "ready": ("In progress", "Review"),
}
MAX_TEXT = 4000


def _text(arguments: Args, key: str) -> str:
    return str(arguments.get(key) or "").strip()


async def _status(_: ToolContext, arguments: Args) -> Args:
    named = _text(arguments, "project")
    projects, problems = await mesh.find(named)
    me = await mesh.viewer()
    found = await asyncio.gather(
        *(mesh.overview(p, me) for p in projects[: mesh.MAX_PROJECTS]), return_exceptions=True
    )
    shown = []
    for project, result in zip(projects, found, strict=False):
        if isinstance(result, ServiceError):
            problems.append(f"{project.name}: {result}")
            if named:
                problems += await mesh.doctor(project)
        elif isinstance(result, BaseException):
            raise result
        else:
            shown.append(result)
    if len(projects) > mesh.MAX_PROJECTS:
        left = ", ".join(p.name for p in projects[mesh.MAX_PROJECTS :])
        problems.append(f"Not looked at: {left}. Name one to see it.")
    return untrusted("agent mesh", projects=shown, problems=problems)


async def _task(_: ToolContext, arguments: Args) -> Args:
    project, task, tasks = await mesh.locate(_text(arguments, "project"), _text(arguments, "task"))
    me = await mesh.viewer()
    detail = await mesh.context(project, task)
    waiting = mesh.waits_on(task, tasks)
    refused = mesh.refusal(project, task, me, waiting, detail.problem)
    handoff: Args = {"allowed": not refused}
    if refused:
        handoff["why_not"] = refused
    else:
        handoff["engineering_delegate"] = {
            "title": f"{task.id} {task.title}".strip()[:120],
            "project": project.name,
            "task": mesh.brief(project, task, detail),
        }
        notes = []
        if task.state == "Ready":
            notes.append("Mesh has no start for it yet: record one with mesh.update.")
        if waiting:
            notes.append(f"Still waiting on {', '.join(waiting)}.")
        if project.path not in (await asyncio.to_thread(workspace_service.projects)).values():
            notes.append(
                f"FirstMate can only be given folders in RAY_PROJECT_ROOTS. Add {project.path}."
            )
        handoff["notes"] = notes
    return untrusted(
        "agent mesh",
        **mesh.described(project, task, tasks, me),
        specification=detail.specification,
        contracts=detail.contracts,
        latest_comments=detail.comments,
        context_problem=detail.problem,
        handoff=handoff,
    )


def _written(text: str) -> str:
    """The words to post, or why they cannot be."""
    if len(text) > MAX_TEXT:
        raise ServiceError(f"Keep the text under {MAX_TEXT} characters.")
    if any(c not in "\n\t" and unicodedata.category(c)[0] == "C" for c in text):
        raise ServiceError("The text has hidden characters in it. Write it again in plain text.")
    if found := secret_scan.find(text, workspace_service.own_secrets()):
        raise ServiceError(f"The text holds {', '.join(found)}. It cannot go into an issue.")
    return text


async def _prepare_update(_: ToolContext, arguments: Args) -> Args:
    action = _text(arguments, "action")
    if action not in _FROM:
        raise ServiceError("action must be start, msg, blocked or ready.")
    text = _text(arguments, "text").replace("\r\n", "\n")
    if action in ("msg", "blocked") and not text:
        raise ServiceError("text is required: the words to post.")
    if action in ("start", "ready") and text:
        raise ServiceError(f"{action} posts Mesh's own line. Send your words with action msg.")
    project, task, _queue = await mesh.locate(_text(arguments, "project"), _text(arguments, "task"))
    me = await mesh.viewer()
    if not project.is_founder(me):
        raise ServiceError(f"{me} is not a founder of {project.repository}.")
    if states := _FROM[action]:
        if task.owners != (me.lower(),):
            owner = ", ".join(task.owners) or "nobody"
            raise ServiceError(f"#{task.number} is assigned to {owner}, not to you alone.")
        if task.state not in states:
            raise ServiceError(f"#{task.number} is {task.state}. That needs {' or '.join(states)}.")
    payload: Args = {
        "title": task.title,
        "project": project.name,
        "repository": project.repository,
        "issue": task.number,
        "task": task.id,
        "action": action,
    }
    if action == "start":
        if not task.pin:
            raise ServiceError("The issue names no approved specification commit.")
        payload["comment"] = f"Implementation started at specification commit `{task.pin}`."
        payload["also"] = "Marks the issue In progress."
    elif action == "msg":
        kind = _text(arguments, "type") or "progress"
        if kind not in _KINDS:
            raise ServiceError(f"type must be one of {', '.join(_KINDS)}.")
        payload["type"] = kind
        payload["comment"] = _written(text)
        payload["also"] = "Nothing else changes."
    elif action == "blocked":
        payload["comment"] = _written(text)
        payload["also"] = "Marks the issue Blocked."
    else:
        number = str(arguments.get("pull_request") or "").strip().lstrip("#")
        if not re.fullmatch(r"[1-9][0-9]{0,9}", number):
            raise ServiceError("pull_request is required: its number.")
        comment = await mesh.pull_request(
            project, task, me, int(number), _text(arguments, "reviewer")
        )
        payload["comment"] = comment
        payload["pull_request"] = int(number)
        payload["reviewer"] = comment.rpartition("@")[2].rstrip(".")
        payload["also"] = "Asks for that review and marks the issue Review."
    return payload


async def _update(_: ToolContext, arguments: Args) -> Args:
    action, number = _text(arguments, "action"), str(int(str(arguments["issue"])))
    (project,), _unread = await mesh.find(_text(arguments, "project"))
    if project.repository != arguments.get("repository"):
        raise ServiceError("That folder now points at another repository. Ask again.")
    comment = str(arguments.get("comment") or "")
    # Options first and ``--`` before the words, so that no text is read as an option.
    argv = [action, "--agent", mesh.AGENT]
    if action == "start":
        _project, task, _queue = await mesh.locate(project.name, number)
        if not task.pin or task.pin not in comment:
            raise ServiceError("The task changed since you saw it. Ask again.")
        argv += ["--", number]
    elif action == "msg":
        argv += ["--type", str(arguments["type"]), "--", number, _written(comment)]
    elif action == "blocked":
        argv += ["--", number, _written(comment)]
    elif action == "ready":
        argv += ["--reviewer", str(arguments["reviewer"])]
        argv += ["--", number, str(int(str(arguments["pull_request"])))]
    else:
        raise ServiceError("action must be start, msg, blocked or ready.")
    done = await mesh.run_mesh(project, *argv, seconds=150)
    if done.code:
        raise ServiceError(f"Mesh refused: {done.err.strip().removeprefix('mesh: ')[:400]}")
    return {
        "done": action,
        "issue": int(number),
        "repository": project.repository,
        "say": f"Mesh recorded it on issue #{number} of {project.repository}.",
    }


def _update_summary(arguments: Args) -> str:
    kind = f" as a {arguments['type']} note" if arguments.get("type") else ""
    return (
        f"Post on issue #{arguments.get('issue')} of {arguments.get('repository')} under your "
        f"GitHub name{kind}: “{arguments.get('comment')}” {arguments.get('also')}"
    )


def _schema(*required: str, **properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


def _about(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, **extra}


_PROJECT = _about("The project. Omit to look at all of them.")
_WHICH = _about("Task id such as API-01, or issue number.")

MESH_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="mesh.status",
        description="The founders' shared task queue (Agent Mesh): who has what, what is free "
        "to start, blocked or waiting for review, and recent messages.",
        parameters=_schema(project=_PROJECT),
        handler=_status,
        timeout_seconds=120,
    ),
    Tool(
        name="mesh.task",
        description="One Agent Mesh task in full: specification, scope, contracts and tests, "
        "and the brief for engineering.delegate. Pass that brief on unchanged.",
        parameters=_schema("task", task=_WHICH, project=_PROJECT),
        handler=_task,
        timeout_seconds=150,
    ),
    Tool(
        name="mesh.update",
        description="Write to an Agent Mesh issue: start a task, post a message, mark it "
        "blocked, or ready for review. Asks the user first.",
        parameters=_schema(
            "task",
            "action",
            task=_WHICH,
            project=_PROJECT,
            action=_about("", enum=list(_FROM)),
            text=_about("For msg and blocked: exactly what is posted. Nothing private."),
            type=_about("For msg.", enum=list(_KINDS)),
            pull_request={"type": "integer", "description": "For ready."},
            reviewer=_about("For ready, only if the user named one."),
        ),
        handler=_update,
        prepare=_prepare_update,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=_update_summary,
        timeout_seconds=180,
    ),
)
