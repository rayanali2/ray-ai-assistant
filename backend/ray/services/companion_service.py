"""What the desktop companion shows, gathered from the records that already exist."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from ray.db.models import Job
from ray.domain.work import JobState
from ray.llm.catalog import label_for
from ray.schemas import (
    CompanionAccount,
    CompanionApproval,
    CompanionJob,
    CompanionRead,
)
from ray.services import (
    job_service,
    policy_service,
    provider_service,
    space_service,
    tool_service,
)


def _words(tool: str) -> str:
    area, _, verb = tool.partition(".")
    return f"{verb or area} {area if verb else ''}".replace("_", " ").strip().capitalize()


# Their descriptions below leave nothing out that would change the answer.
_DECIDED_HERE = {
    "engineering.start_firstmate", "engineering.delegate", "plans.start",
    "providers.change_project", "ray.repair",
}  # fmt: skip


def describe(tool: str, payload: dict[str, object]) -> tuple[str, str]:
    """A request in one line, and what approving it does. Never the text it carries."""
    title = str(payload.get("title") or "")
    about = f": {title}" if title else ""
    project = str(payload.get("project") or "")
    who = label_for(str(payload.get("provider") or "")) if payload.get("provider") else "An agent"
    if tool == "providers.change_project":
        return (
            f"{who} wants to change {project}{about}",
            "Works in a separate copy on a new branch. Your files and main are not touched.",
        )
    if tool == "plans.start":
        tasks = payload.get("tasks")
        count = len(tasks) if isinstance(tasks, list) else 0
        return (
            f"Start the plan “{payload.get('title')}”",
            f"Begins its {count} tasks. Coding ones work on branches of their own.",
        )
    if tool == "engineering.start_firstmate":
        return (
            "Start FirstMate",
            "Runs it in the background on your Claude subscription. It also goes on with its "
            "own unfinished tasks.",
        )
    if tool == "night.add":
        return (
            f"Let a task in {project} run unattended",
            "It waits until an allowance is about to expire, and works on a branch of its own.",
        )
    if tool == "engineering.delegate" and payload.get("to") == "codevisor":
        return (
            f"Codevisor wants to start work on {project or 'a project'}{about}",
            "One agent works in a separate copy. Nothing is merged.",
        )
    if tool == "engineering.delegate":
        return (
            f"FirstMate wants to start work on {project or 'a project'}{about}",
            "Its workers use your accounts and open a pull request. Nothing is merged.",
        )
    if tool == "ray.repair":
        return (
            f"Change Ray itself{about}",
            "Works in a separate copy and runs the tests. The Ray you are using is not changed.",
        )
    if tool == "ray.activate":
        return (
            "Switch Ray to a new version",
            "Backs up first, restarts Ray, and goes back by itself if the new one is not healthy.",
        )
    return _words(tool), "Open Ray to read exactly what it would do."


def _state(job: Job) -> JobState:
    """A companion installed before stages existed reads only this, and calls "running" working.

    So work that nobody has begun is sent as waiting to start, and work that is stuck at a
    question as needing its owner.
    """
    if job.state == "running":
        at = job_service.stage(job)
        if at in ("submitted", "acknowledged", "queued"):
            return "queued"
        if at == "waiting":
            return "needs_you"
    return cast(JobState, job.state)


async def read(session: AsyncSession, user_id: uuid.UUID) -> CompanionRead:
    now = datetime.now(UTC)
    accounts = [
        CompanionAccount(
            name=provider.name,
            label=provider.label,
            state=provider.state,
            short=policy_service.short(provider.limits),
            week=policy_service.week(provider.limits),
        )
        for provider in await provider_service.list_providers(session)
        if provider.state != "not_set_up"
    ]
    jobs = [
        *await job_service.recent(session, user_id, limit=20, unfinished=True),
        *(await job_service.finished_since(session, user_id, now - timedelta(days=1)))[:5],
    ]
    approvals = []
    for item in await tool_service.list_pending(session, user_id):
        summary, consequence = describe(item.tool_name, item.payload)
        approvals.append(
            CompanionApproval(
                id=item.id,
                tool=item.tool_name,
                summary=summary,
                consequence=consequence,
                decide_here=item.tool_name in _DECIDED_HERE,
                created_at=item.created_at,
            )
        )
    return CompanionRead(
        generated_at=now,
        accounts=accounts,
        jobs=[
            CompanionJob(
                id=job.id,
                title=job.title,
                provider=label_for(str(job.route.get("provider", "")))
                if job.route.get("provider")
                else job.external_system.capitalize(),
                state=_state(job),
                stage=job_service.stage(job),
                activity=job_service.standing(job),
                updated_at=job.updated_at,
                actions=job_service.actions(job),
                conversation_id=job.conversation_id,
            )
            for job in jobs
        ],
        approvals=approvals,
        workspace=await space_service.latest(session, user_id),
    )
