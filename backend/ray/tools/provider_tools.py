"""Handing real work to another AI provider (ADR-0023).

Each call is pinned: the provider that was asked answers, or the call reports that it
failed. Nothing here substitutes one model's answer for another's.
"""

import asyncio
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

from ray.config import get_settings
from ray.llm.base import CompletionRequest, LLMError, LLMMessage
from ray.llm.catalog import CATALOG, ProviderEntry, resolve
from ray.llm.registry import get_registry, pinned_provider, pinned_to
from ray.services import workspace_service
from ray.services.errors import ServiceError
from ray.tools.manager import Tool, ToolContext

MAX_ANSWER_CHARS = 12_000

_NAMES = ", ".join(entry.name for entry in CATALOG)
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
    can_edit: bool = False,
    system: str = _BRIEF + _HONEST,
) -> dict[str, object]:
    """One provider's own answer, or the reason it gave none."""
    request = CompletionRequest(
        messages=[LLMMessage(role="user", content=task)],
        system=system,
        effort="thorough",
        workspace=workspace,
        can_edit=can_edit,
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


async def _ask(_: ToolContext, arguments: dict[str, object]) -> dict[str, object]:
    task = _task(arguments)
    entries = _entries(arguments.get("providers"))
    results = await asyncio.gather(*(ask_provider(entry, task) for entry in entries))
    return {"results": list(results)}


def _coder(arguments: dict[str, object]) -> ProviderEntry:
    # Someone asked for by name does the work; the model cannot hand it to another.
    entry = _entries(pinned_provider() or arguments.get("provider") or "claude_cli")[0]
    if entry.projects == "none":
        raise ServiceError(f"{entry.label} cannot work in a project. Use claude_cli or codex_cli.")
    return entry


def _prepare_change(arguments: dict[str, object]) -> dict[str, object]:
    project = workspace_service.find(str(arguments.get("project", "")))
    return {
        "project": project.name,
        "task": _task(arguments),
        "provider": _coder(arguments).name,
    }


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


async def _change(_: ToolContext, arguments: dict[str, object]) -> dict[str, object]:
    task, entry = _task(arguments), _coder(arguments)
    repository = await asyncio.to_thread(workspace_service.find, str(arguments.get("project", "")))
    async with workspace_service.changing(repository) as (directory, branch):
        result = await ask_provider(
            entry,
            task,
            workspace=directory,
            can_edit=True,
            system=f"{_BRIEF} The working directory is a separate checkout of the project. "
            "Make the change there. Do not commit, push, or touch anything outside it. "
            "Finish with a short summary of what you changed and what you could not check.",
        )
        changed = await workspace_service.changes(directory, repository)
    report: dict[str, object] = {"project": repository.name, **result, "changes": changed}
    if changed:
        report |= {"branch": branch, "folder": str(directory)}
    return report


def _string(description: str) -> dict[str, object]:
    return {"type": "string", "description": description}


_WORK: dict[str, Any] = {
    "type": "object",
    "properties": {
        "project": _string("Project folder name."),
        "task": _string("What to do, complete enough to stand on its own."),
        "provider": {"type": "string", "enum": ["claude_cli", "codex_cli"]},
    },
    "required": ["project", "task"],
}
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
        description="Have a coding provider change one of the user's projects on a new "
        "branch in a separate checkout. Asks the user first.",
        parameters=_WORK,
        handler=_change,
        prepare=_prepare_change,
        side_effect=True,
        standing_allow_eligible=False,
        summarise=lambda args: (
            f"Let {_coder(args).label} change {args.get('project')} on a new branch: "
            f"{args.get('task')}"
        ),
        timeout_seconds=_TIMEOUT,
    ),
)
