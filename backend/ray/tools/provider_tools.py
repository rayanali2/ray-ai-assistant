"""Handing real work to another AI provider (ADR-0023).

Each call is pinned: the provider that was asked answers, or the call reports that it
failed. Nothing here substitutes one model's answer for another's.
"""

import asyncio
import re
import uuid
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

from ray.config import get_settings
from ray.core import addressing, plans, situation
from ray.core.jobs import get_runner
from ray.domain.work import Intent, JobKind
from ray.llm.base import CompletionRequest, LLMError, LLMMessage
from ray.llm.catalog import BY_NAME, CATALOG, ProviderEntry, label_for, resolve
from ray.llm.registry import get_registry, pinned_provider, pinned_to
from ray.services import job_service, tool_service, workspace_service
from ray.services.errors import ServiceError
from ray.tools.manager import Tool, ToolContext

MAX_ANSWER_CHARS = 12_000

_NAMES = ", ".join(entry.label for entry in CATALOG)
_BRIEF = "You are answering on behalf of Ray, a personal assistant. Do the task and report back."
# Some models claim to have opened a file or run a command, and make up the result.
_HONEST = (
    " You cannot see this computer's files, run commands, or use the person's accounts from "
    "here. If the task needs that, say you cannot do it. Never claim to have done something "
    "you did not do, and never make up its result."
)


async def ask_provider(
    entry: ProviderEntry,
    task: str,
    *,
    workspace: Path | None = None,
    system: str = _BRIEF + _HONEST,
) -> dict[str, object]:
    """One provider's own answer, or the reason it gave none."""
    request = CompletionRequest(
        messages=[LLMMessage(role="user", content=task)],
        system=system,
        effort="thorough",
        workspace=workspace,
    )
    try:
        with pinned_to(entry.name):
            completion = await get_registry().complete(request, role="delegate")
    except LLMError as exc:
        return {"provider": entry.label, "ok": False, "error": str(exc)}
    return {
        "provider": entry.label,
        "ok": True,
        "model": completion.model,
        "answer": completion.text.strip()[:MAX_ANSWER_CHARS],
    }


def _entries(value: object) -> list[ProviderEntry]:
    names = value if isinstance(value, list) else str(value or "").split(",")
    found: dict[str, ProviderEntry] = {}
    for name in names:
        entry = resolve(str(name))
        if entry is None:
            raise ServiceError(f"Unknown provider {name!r}. Choose from: {_NAMES}.")
        found[entry.name] = entry
    if not found:
        raise ServiceError("Name at least one provider.")
    return list(found.values())


def _task(arguments: dict[str, object]) -> str:
    task = str(arguments.get("task", "")).strip()
    if not task:
        raise ServiceError("task is required.")
    return task


async def _ask(ctx: ToolContext, arguments: dict[str, object]) -> dict[str, object]:
    task = _task(arguments)
    entries = _entries(arguments.get("providers"))
    ref = str(arguments.get("plan") or arguments.get("plan_id") or "")
    if ref or plans.review_requested(ctx.request) or plans.review_requested(task):
        task = await plans.review_prompt(
            ctx.session,
            ctx.user_id,
            ctx.request or "Review the plan.",
            ref,
            job_service.Here(ctx.conversation_id, ctx.workspace_id),
        )
    else:
        # They see nothing of this conversation, so what it is about goes with the question.
        background, _ = await situation.for_worker(
            ctx.session,
            ctx.user_id,
            job_service.Here(ctx.conversation_id, ctx.workspace_id),
            task,
            notes=False,
        )
        if background:
            task = f"{task}\n\nBackground, for reference:\n{background}"
    results = await asyncio.gather(*(ask_provider(entry, task) for entry in entries))
    return {"results": list(results)}


def _coder(arguments: dict[str, object]) -> ProviderEntry:
    # Someone asked for by name does the work; the model cannot hand it to another.
    entry = _entries(pinned_provider() or arguments.get("provider") or "claude_cli")[0]
    if entry.projects == "none":
        raise ServiceError(f"{entry.label} cannot work in a project. Use Claude or ChatGPT.")
    return entry


async def _prepare_change(ctx: ToolContext, arguments: dict[str, object]) -> dict[str, object]:
    project = await asyncio.to_thread(workspace_service.find, str(arguments.get("project", "")))
    title, task = str(arguments.get("title") or _task(arguments))[:120], _task(arguments)
    here = job_service.Here(ctx.conversation_id, ctx.workspace_id)
    context, _ = await situation.for_worker(
        ctx.session, ctx.user_id, here, task, project=project.name
    )
    ready: dict[str, object] = {
        "project": project.name,
        "title": title,
        "task": task,
        "context": context,
        "acceptance": arguments.get("acceptance") or [],
        **await job_choices(ctx, "code", str(arguments.get("provider") or "")),
    }
    return await not_twice(ctx, "providers.change_project", "project", ready)


def named_provider(request: str, wanted: str) -> str:
    """Whom the person named. A name that only the model came up with does not count."""
    address = addressing.read(request)
    if address.named:
        return address.named[0].entry.name
    if wanted and _mentioned(said := _entries(wanted)[0], request):
        return said.name
    return ""


async def job_choices(ctx: ToolContext, intent: Intent, wanted: str) -> dict[str, object]:
    """Who does a job, on which model, as it is shown for approval and then followed.

    Whoever the person named does it. A provider that only the model chose does not
    count, because the person has a route of their own for this kind of work.
    """
    address = addressing.read(ctx.request)
    selected: str = pinned_provider() or ""
    if wanted and not address.named:
        said = _entries(wanted)[0]
        if _mentioned(said, ctx.request):
            selected = said.name
    route = await plans.route_for(
        ctx.session, ctx.user_id, intent, selected, address=address, workspace_id=ctx.workspace_id
    )
    if BY_NAME[route.provider].projects != "edit":
        raise ServiceError(f"{label_for(route.provider)} cannot change a project.")
    return {
        "provider": route.provider,
        "route": route.model_dump(mode="json"),
        "request": ctx.request,
        "workspace_id": str(ctx.workspace_id) if ctx.workspace_id else "",
    }


def _mentioned(entry: ProviderEntry, request: str) -> bool:
    said = request.lower()
    return any(
        re.search(rf"\b{re.escape(name.lower())}\b", said)
        for name in (entry.label, *entry.aliases, *entry.families)
    )


async def _review(_: ToolContext, arguments: dict[str, object]) -> dict[str, object]:
    task, entry = _task(arguments), _coder(arguments)
    repository = await asyncio.to_thread(workspace_service.find, str(arguments.get("project", "")))
    checkout: AbstractAsyncContextManager[Path] = workspace_service.reading(repository)
    async with checkout as directory:
        result = await ask_provider(
            entry,
            task,
            workspace=directory,
            system=f"{_BRIEF} The working directory is a read-only copy of the project's "
            "latest commit. Read what you need and cite files by path. Change nothing.",
        )
    return {"project": repository.name, **result}


async def start_job(
    ctx: ToolContext, kind: JobKind, arguments: dict[str, object]
) -> dict[str, object]:
    """Turn an approved call into a job that outlives it. One approval makes one job."""
    space = str(arguments.get("workspace_id") or "")
    route = arguments.get("route")
    job, _ = await job_service.create(
        ctx.session,
        ctx.user_id,
        kind=kind,
        title=str(arguments["title"]),
        request=str(arguments.get("request") or ctx.request),
        key=job_service.request_key(str(ctx.invocation_id or uuid.uuid4())),
        contract={
            key: arguments[key]
            for key in (
                "project",
                "project_path",
                "remote",
                "task",
                "acceptance",
                "constraints",
                "context",
                "open",
                "errors",
                "base",
                "harness",
            )
            if arguments.get(key)
        },
        route=route if isinstance(route, dict) else {},
        conversation_id=ctx.conversation_id,
        workspace_id=uuid.UUID(space) if space else None,
        external_system=kind if kind in ("firstmate", "codevisor") else "",
    )
    get_runner().start(job.id)
    job = await _handed_over(ctx, job.id)
    return {
        "job": str(job.id),
        "title": job.title,
        "stage": job_service.stage(job),
        "say": job_service.standing(job),
    }


HAND_OVER_SECONDS = 8


async def _handed_over(ctx: ToolContext, job_id: uuid.UUID) -> Any:
    """The job once it has left Ray's hands, or as it is after a few seconds.

    Scheduling it is not the same as anybody having it, so what is reported comes from the
    job's own record.
    """
    for _ in range(HAND_OVER_SECONDS * 4):
        job = await job_service.get(ctx.session, job_id)
        if job_service.stage(job) != "queued" and (job.activity or not job.external_system):
            break
        await asyncio.sleep(0.25)
    return job


async def not_twice(
    ctx: ToolContext, tool: str, kind: JobKind, ready: dict[str, object]
) -> dict[str, object]:
    """Asking about work must not start it, or ask for approval of it, a second time.

    The same work for somebody else is a new decision, so that is let through.
    """
    title, project = str(ready["title"]), str(ready["project"])

    def whom(payload: dict[str, object]) -> tuple[object, ...]:
        route = payload.get("route")
        chosen = route if isinstance(route, dict) else {}
        return payload.get("provider"), chosen.get("model"), chosen.get("effort")

    for item in await tool_service.list_pending(ctx.session, ctx.user_id):
        # Two pieces of work asked for in one message are two. The same message sent again is not.
        same = str(item.payload.get("title")).lower() == title.lower() or (
            item.created_at < ctx.began
            and job_service.says_what(ctx.request)
            and item.payload.get("request") == ctx.request
        )
        if (
            same
            and item.tool_name == tool
            and item.conversation_id == ctx.conversation_id
            and item.payload.get("project") == project
            and whom(item.payload) == whom(ready)
        ):
            raise ServiceError(
                f"“{item.payload.get('title')}” is already waiting for the user's approval. "
                "Nothing has started. Tell them so; do not ask again."
            )
    job = await job_service.under_way(
        ctx.session, ctx.user_id, kind, project, title, ctx.request, ctx.began
    )
    if job is not None:
        raise ServiceError(
            f"That was already asked for: “{job.title}”. {job_service.standing(job)} "
            "Tell the user how it stands. Cancel it first to start over."
        )
    return ready


async def _change(ctx: ToolContext, arguments: dict[str, object]) -> dict[str, object]:
    return await start_job(ctx, "project", arguments)


def _string(description: str) -> dict[str, object]:
    return {"type": "string", "description": description}


_WORK: dict[str, Any] = {
    "type": "object",
    "properties": {
        "project": _string("Project folder name."),
        "task": _string("What to do, complete enough to stand on its own."),
        "provider": {"type": "string", "enum": ["Claude", "ChatGPT"]},
    },
    "required": ["project", "task"],
}
_CHANGE: dict[str, Any] = {
    "type": "object",
    "properties": {
        **_WORK["properties"],
        "title": _string("A few words naming the change."),
        "acceptance": {
            "type": "array",
            "items": {"type": "string"},
            "description": "What must be true when it is done.",
        },
        "provider": {
            "type": "string",
            "enum": ["Claude", "ChatGPT"],
            "description": "Only if the user named one.",
        },
    },
    "required": ["project", "title", "task"],
}


def who(arguments: dict[str, object]) -> str:
    """The provider, model and effort an approval is about."""
    route = arguments.get("route")
    chosen = route if isinstance(route, dict) else {}
    details = [str(chosen[key]) for key in ("model", "effort") if chosen.get(key)]
    label = label_for(str(arguments.get("provider", "")))
    return f"{label} ({', '.join(details)})" if details else label


# Longer than the provider's own limit, so the provider's error is the one reported.
_TIMEOUT = get_settings().delegation_timeout_seconds + 30

PROVIDER_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="providers.ask",
        description="Ask one or more other AI providers and get their own answers back. "
        "Several are asked at the same time.",
        parameters={
            "type": "object",
            "properties": {
                "providers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"Any of: {_NAMES}.",
                },
                "task": _string("The question or task, complete enough to stand on its own."),
                "plan": _string("For a plan review, give the plan id or latest."),
            },
            "required": ["providers", "task"],
        },
        handler=_ask,
        timeout_seconds=_TIMEOUT,
    ),
    Tool(
        name="providers.review_project",
        description="Have a coding provider read one of the user's projects and answer a "
        "question about it. It sees the latest commit and changes nothing.",
        parameters=_WORK,
        handler=_review,
        timeout_seconds=_TIMEOUT,
    ),
    Tool(
        name="providers.change_project",
        description="Have a coding provider change one of the user's projects, in the "
        "background, on a new branch in a separate checkout. Its tests are run. Nothing is "
        "merged or pushed. Asks the user first.",
        parameters=_CHANGE,
        handler=_change,
        prepare=_prepare_change,
        side_effect=True,
        # It ends in a branch nobody has merged, so it can always be thrown away.
        summarise=lambda args: (
            f"Let {who(args)} change {args.get('project')} on a new branch: {args.get('task')}"
        ),
    ),
)
