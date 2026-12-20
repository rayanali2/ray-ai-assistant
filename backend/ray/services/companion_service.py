"""What the desktop companion shows, gathered from the records that already exist."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from ray.llm.catalog import label_for
from ray.schemas import (
    CompanionAccount,
    CompanionApproval,
    CompanionJob,
    CompanionRead,
)
from ray.services import job_service, policy_service, provider_service, tool_service


def _words(tool: str) -> str:
    area, _, verb = tool.partition(".")
    return f"{verb or area} {area if verb else ''}".replace("_", " ").strip().capitalize()


def describe(tool: str, payload: dict[str, object]) -> tuple[str, str]:
    """A request in one line, and what approving it does. Never the text it carries."""
    project = str(payload.get("project") or "")
    who = label_for(str(payload.get("provider") or "")) if payload.get("provider") else "An agent"
    if tool == "providers.change_project":
        return (
            f"{who} wants to change {project}",
            "Works in a separate copy on a new branch. Your files and main are not touched.",
        )
    if tool == "engineering.delegate":
        return (
            f"FirstMate wants to start work on {project or 'a project'}",
            "Its workers use your accounts and open a pull request. Nothing is merged.",
        )
    if tool == "ray.repair":
        return (
            "Change Ray itself",
            "Works in a separate copy and runs the tests. The Ray you are using is not changed.",
        )
    if tool == "ray.activate":
        return (
            "Switch Ray to a new version",
            "Backs up first, restarts Ray, and goes back by itself if the new one is not healthy.",
        )
    return _words(tool), "Open Ray to read exactly what it would do."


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
                state=job_service.to_read(job).state,
                activity=job.activity,
                updated_at=job.updated_at,
                actions=job_service.actions(job),
            )
            for job in jobs
        ],
        approvals=approvals,
    )
