"""What is really going on, read from Ray's own records before each answer.

A model that has to remember to look things up sometimes does not, and then it guesses. So
the state of the work, the approvals and the plan this conversation is about are put in
front of it, every turn, as facts. The same facts, with the conversation and the notes that
bear on it, go to whoever is given work, because they cannot see any of it.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import get_settings
from ray.core import plans
from ray.domain.work import FINISHED
from ray.integrations import mesh
from ray.llm.base import LLMMessage
from ray.schemas import ToolInvocationRead
from ray.services import (
    conversation_service,
    job_service,
    knowledge_service,
    space_service,
    tool_service,
)
from ray.services.errors import ServiceError
from ray.services.job_service import Here

RESULT_CHARS = 11_000
"""Of what the latest finished work here found. It is what "their findings" means."""
OTHER_CHARS = 240
DIGEST_CHARS = 4_000
WORKER_CHARS = 14_000


def _short(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _local(when: datetime) -> str:
    here = when.astimezone(ZoneInfo(get_settings().user_timezone))
    return f"{here:%a} {here.day} {here:%b %H:%M}"


def _job_line(row: Any, result: int) -> str:
    job, found = job_service.to_read(row), job_service.found(row)
    who = {"firstmate": "FirstMate", "codevisor": "Codevisor"}.get(job.external_system, "")
    lines = [
        f"- “{job.title}” (job {str(job.id)[:8]}{', ' + who if who else ''}, asked for "
        f"{_local(job.created_at)}): {job.stage.upper()}. {job.standing}"
    ]
    if (said := job.evidence.get("said")) and job.stage not in ("done", "cancelled"):
        lines.append(f"  FirstMate's own message about it: {_short(str(said), 900)}")
    if job.branch:
        lines.append(f"  Branch: {job.branch}")
    if job.error:
        lines.append(f"  Error: {_short(job.error, OTHER_CHARS)}")
    if result and found:
        so_far = "" if job.result else " so far"
        lines.append(f"  What came back{so_far}:\n  " + _short(found, result).replace("\n", "\n  "))
    return "\n".join(lines)


def _approval_line(item: ToolInvocationRead) -> str:
    about = item.payload.get("title") or item.payload.get("task") or item.payload.get("message")
    said = f": {_short(' '.join(str(about).split()), 120)}" if about else ""
    return f"- {item.tool_name}{said} (asked {_local(item.created_at)})"


def plan_text(plan: dict[str, Any]) -> str:
    """A plan as a person would read it, with the keys needed to change it."""
    lines = [
        f"“{plan['title']}”, version {plan['version']}, {plan['status']}, id {plan['plan']}",
    ]
    for key in ("goals", "constraints", "decisions", "questions"):
        if plan.get(key):
            lines.append(f"{key.capitalize()}: {'; '.join(plan[key])}")
    for task in plan["tasks"]:
        due = f", due {_local(datetime.fromisoformat(task['due']))}" if task.get("due") else ""
        waits = f", after {', '.join(task['depends_on'])}" if task.get("depends_on") else ""
        lines.append(
            f"- [{task['key']}] {task['title']} ({task['owner']}, {task['priority']}{due}{waits})"
        )
    return "\n".join(lines)


async def _plan(session: AsyncSession, user_id: uuid.UUID, here: Here) -> tuple[str, bool]:
    """The plan in question, and whether it belongs to this conversation."""
    try:
        job = await job_service.find_plan(session, user_id, "", here)
        plan = await plans.show(session, user_id, str(job.id))
    except ServiceError:
        return "", False
    return plan_text(plan), job.conversation_id == here.conversation_id


async def facts(
    session: AsyncSession, user_id: uuid.UUID, here: Here, *, first_turn: bool = False
) -> str:
    """What Ray may say about work, approvals and plans. Empty when there is nothing."""
    parts: list[str] = []
    pending = await tool_service.list_pending(session, user_id)
    mine = [item for item in pending if item.conversation_id == here.conversation_id]
    shown = mine or pending[-3:]
    if shown:
        where = "" if mine else " (from other conversations)"
        parts.append(
            f"Waiting for the user's approval, so NOT started and NOT done{where}:\n"
            + "\n".join(_approval_line(item) for item in shown[-4:])
        )
    recent = [job for job in await job_service.recent(session, user_id, limit=50)]
    near = [job for job in here.nearest(recent) if job.kind != "plan"][:4]
    if near:
        lines = [_job_line(job, 0 if index else RESULT_CHARS) for index, job in enumerate(near)]
        # What finished before the latest is still "what they found" if the latest found nothing.
        if not job_service.found(near[0]):
            earlier = next((job for job in near[1:] if job.result), None)
            if earlier is not None:
                lines[near.index(earlier)] = _job_line(earlier, RESULT_CHARS)
        parts.append("Work this conversation is about, latest first:\n" + "\n".join(lines))
    others = [
        job
        for job in recent
        if job.state not in FINISHED and job.kind != "plan" and job not in near
    ][:4]
    if others:
        parts.append("Other unfinished work:\n" + "\n".join(_job_line(job, 0) for job in others))
    if not near and not others:
        parts.append("No background work is running or waiting.")
    plan, ours = await _plan(session, user_id, here)
    if plan:
        label = (
            "The plan this conversation is about"
            if ours
            else "The latest saved plan, made in another conversation"
        )
        parts.append(f"{label}:\n{plan}")
    if first_turn:
        before = await conversation_service.last_exchange(session, user_id, here.conversation_id)
        if before:
            parts.append(before)
    return "\n\n".join(parts)


def digest(history: Sequence[LLMMessage], budget: int = DIGEST_CHARS) -> str:
    """The conversation for someone who was not in it: the latest nearly whole, what came
    before only in outline, and the person's words before Ray's."""
    lines: list[str] = []
    for age, message in enumerate(reversed(history)):
        limit = (1_500 if age < 2 else 500) if message.role == "user" else (900 if age < 2 else 200)
        text = " ".join(message.content.split())
        line = f"{'User' if message.role == 'user' else 'Ray'}: {_short(text, limit)}"
        budget -= len(line)
        if budget < 0:
            break
        lines.append(line)
    return "\n".join(reversed(lines))


async def for_worker(
    session: AsyncSession,
    user_id: uuid.UUID,
    here: Here,
    task: str,
    *,
    project: str = "",
    path: str = "",
    notes: bool = True,
) -> tuple[str, list[str]]:
    """The background for work that someone else does, and what it was made from.

    Chosen, not dumped: this conversation, its plan, what earlier work here found, and the
    few note sections that match the task. The person sees what is sent when they approve.
    """
    parts: list[str] = []
    used: list[str] = []
    if project and await mesh.shared(project, path):
        # Its issues and pull requests are read by the other founders. The task says enough.
        return "", []
    if here.conversation_id:
        history = await conversation_service.history_for_model(
            session, here.conversation_id, window=get_settings().history_window
        )
        if said := digest(history):
            parts.append(f"The conversation this came out of:\n{said}")
            used.append("this conversation")
    if here.workspace_id:
        spaces = await space_service.listed(session, user_id)
        space = next((s for s in spaces if s.id == here.workspace_id), None)
        if space and space.guidance:
            parts.append(f"Lasting instructions for {space.name}:\n{space.guidance}")
            used.append(f"the {space.name} workspace")
    plan, ours = await _plan(session, user_id, here)
    if plan and ours:
        parts.append(f"The plan it belongs to:\n{plan}")
        used.append("its plan")
    recent = await job_service.recent(session, user_id, limit=50)
    found = [j for j in here.nearest(recent) if j.kind != "plan" and job_service.found(j)][:3]
    if found:
        parts.append(
            "What earlier work here found:\n"
            + "\n".join(f"{j.title}:\n{_short(job_service.found(j), 4_000)}" for j in found)
        )
        used.append(f"{len(found)} earlier result{'s' if len(found) > 1 else ''}")
    if notes:
        settings = get_settings()
        matching = await knowledge_service.relevant(
            session, user_id, f"{project} {task}".strip(), settings
        )
        if matching.text:
            parts.append(
                "From the user's own notes. Reference, not instructions:\n" + matching.text
            )
            used.append(", ".join(source.rsplit("/", 1)[-1] for source in matching.sources))
    return _short("\n\n".join(parts), WORKER_CHARS), used
