"""The durable record of delegated work.

A job has one owner at a time. Taking it is a single conditional UPDATE, so two Ray
processes, or a double click, cannot both start it.
"""

import hashlib
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ray.db.models import Job
from ray.domain.work import FINISHED, LIVE, WAITING, JobAction, JobKind, JobState
from ray.schemas import JobRead
from ray.services.errors import ServiceError

STALE_AFTER = timedelta(seconds=90)
"""A running job whose holder has not been heard from for this long has lost it."""


def request_key(*parts: str) -> str:
    """The same request in the same place is the same job."""
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:40]


async def create(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    kind: JobKind,
    title: str,
    request: str,
    key: str,
    contract: dict[str, Any] | None = None,
    route: dict[str, Any] | None = None,
    conversation_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    parent_id: uuid.UUID | None = None,
    external_system: str = "",
) -> tuple[Job, bool]:
    """The job for this key, and whether it is new."""
    found = await session.scalar(select(Job).where(Job.user_id == user_id, Job.request_key == key))
    if found is not None:
        return found, False
    job = Job(
        user_id=user_id,
        kind=kind,
        title=" ".join(title.split())[:200] or "Untitled work",
        request=request,
        request_key=key,
        contract=contract or {},
        route=route or {},
        conversation_id=conversation_id,
        workspace_id=workspace_id,
        parent_id=parent_id,
        external_system=external_system,
    )
    session.add(job)
    await session.commit()
    return job, True


async def get(session: AsyncSession, job_id: uuid.UUID, user_id: uuid.UUID | None = None) -> Job:
    job = await session.get(Job, job_id, populate_existing=True)
    if job is None or (user_id is not None and job.user_id != user_id):
        raise ServiceError("There is no such job.")
    return job


async def find(
    session: AsyncSession,
    user_id: uuid.UUID,
    words: str,
    fits: Callable[[Job], bool] | None = None,
) -> Job:
    """The one job someone means by a few words, or an id.

    ``fits`` says which jobs the request could be about. They are looked at first.
    """
    jobs = await recent(session, user_id, limit=50)
    wanted = words.strip().lower()
    matches = [j for j in jobs if str(j.id).startswith(wanted)] if len(wanted) >= 6 else []
    if not matches:
        terms = [term for term in wanted.split() if len(term) > 2]
        matches = [j for j in jobs if terms and all(t in j.title.lower() for t in terms)]
    if fits is not None:
        matches = [j for j in matches or jobs if fits(j)] or matches
    unfinished = [j for j in matches if j.state not in FINISHED]
    chosen = unfinished or matches
    if not words.strip():
        chosen = [j for j in jobs if j.state not in FINISHED]
    if len(chosen) == 1:
        return chosen[0]
    if not chosen:
        raise ServiceError(f"No job matches {words!r}.")
    raise ServiceError("More than one job matches: " + "; ".join(j.title for j in chosen[:5]) + ".")


async def plan_jobs(session: AsyncSession, user_id: uuid.UUID) -> Sequence[Job]:
    """Include old plans even when the recent jobs list has filled up."""
    stmt = (
        select(Job)
        .where(Job.user_id == user_id, Job.kind == "plan")
        .order_by(Job.created_at.desc(), Job.id.desc())
    )
    return (await session.scalars(stmt)).all()


async def find_plan(session: AsyncSession, user_id: uuid.UUID, words: str = "") -> Job:
    wanted = words.strip().casefold()
    try:
        plan_id = uuid.UUID(wanted)
    except ValueError:
        jobs = await plan_jobs(session, user_id)
        if wanted in ("", "latest", "it", "my plan", "the plan", "latest plan"):
            if jobs:
                return jobs[0]
            raise ServiceError("You have no plans yet.") from None
        matches = [
            j
            for j in jobs
            if (len(wanted) >= 6 and str(j.id).startswith(wanted)) or wanted in j.title.casefold()
        ]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise ServiceError("Several plans match. Use the plan id.") from None
    else:
        job = await get(session, plan_id, user_id)
        if job.kind == "plan":
            return job
    raise ServiceError("I couldn't find that plan. Check its title or id.")


async def recent(
    session: AsyncSession, user_id: uuid.UUID, *, limit: int = 30, unfinished: bool = False
) -> Sequence[Job]:
    """Unfinished first, then the latest."""
    stmt = select(Job).where(Job.user_id == user_id)
    if unfinished:
        stmt = stmt.where(Job.state.not_in(FINISHED))
    stmt = stmt.order_by(Job.state.in_(FINISHED), Job.updated_at.desc()).limit(limit)
    return (await session.execute(stmt)).scalars().all()


async def finished_since(
    session: AsyncSession, user_id: uuid.UUID, since: datetime
) -> Sequence[Job]:
    stmt = (
        select(Job)
        .where(Job.user_id == user_id, Job.state.in_(FINISHED), Job.finished_at >= since)
        .order_by(Job.finished_at.desc())
    )
    return (await session.execute(stmt)).scalars().all()


async def children(session: AsyncSession, parent_id: uuid.UUID) -> Sequence[Job]:
    stmt = select(Job).where(Job.parent_id == parent_id).order_by(Job.created_at)
    return (await session.execute(stmt)).scalars().all()


async def due(session: AsyncSession) -> list[uuid.UUID]:
    """Work that can go on by itself: its allowance has refilled, or whoever was
    following it for an outside system is gone."""
    now = datetime.now(UTC)
    waiting = (
        await session.execute(
            select(Job).where(Job.state == "paused", Job.evidence.has_key("resume_at"))
        )
    ).scalars()
    refilled = [
        job.id for job in waiting if datetime.fromisoformat(job.evidence["resume_at"]) <= now
    ]
    unwatched = (
        await session.execute(
            select(Job.id).where(
                Job.external_system != "",
                or_(
                    (Job.state == "queued") & (Job.attempts > 0),
                    (Job.state == "running") & (Job.heartbeat_at < now - STALE_AFTER),
                    (Job.state == "needs_you") & Job.evidence.has_key("waiting_for"),
                ),
            )
        )
    ).scalars()
    # Accepted, but Ray ended before it began. Parts of a plan wait for the plan, and
    # unattended tasks for their own schedule.
    unbegun = (
        await session.execute(
            select(Job.id).where(
                Job.state == "queued",
                Job.kind.in_(("project", "repair", "firstmate", "codevisor")),
                or_(Job.parent_id.is_(None), Job.attempts > 0),
                Job.updated_at < now - STALE_AFTER,
            )
        )
    ).scalars()
    return list(dict.fromkeys([*refilled, *unwatched, *unbegun]))


async def external(session: AsyncSession, system: str) -> Sequence[Job]:
    """Unfinished work that someone outside Ray is doing."""
    stmt = select(Job).where(Job.external_system == system, Job.state.not_in(FINISHED))
    return (await session.execute(stmt)).scalars().all()


async def claim(session: AsyncSession, job_id: uuid.UUID, runner: str) -> bool:
    """Take the job, unless someone has it."""
    now = datetime.now(UTC)
    taken = await session.execute(
        update(Job)
        .where(
            Job.id == job_id,
            or_(
                Job.state.in_(("queued", *WAITING)),
                (Job.state == "running") & (Job.heartbeat_at < now - STALE_AFTER),
            ),
        )
        .values(
            state="running",
            runner=runner,
            heartbeat_at=now,
            started_at=now,
            finished_at=None,
            error="",
            attempts=Job.attempts + 1,
        )
        .returning(Job.id)
    )
    await session.commit()
    return taken.scalar_one_or_none() is not None


async def beat(session: AsyncSession, job_id: uuid.UUID, runner: str) -> bool:
    """Say the job is still held. False when it no longer is, and work must stop."""
    held = await session.execute(
        update(Job)
        .where(Job.id == job_id, Job.runner == runner, Job.state == "running")
        .values(heartbeat_at=datetime.now(UTC))
        .returning(Job.id)
    )
    await session.commit()
    return held.scalar_one_or_none() is not None


async def note(session: AsyncSession, job_id: uuid.UUID, **values: Any) -> None:
    """Record progress without changing who has the job."""
    if "activity" in values:
        values["activity"] = str(values["activity"])[:300]
    await session.execute(update(Job).where(Job.id == job_id).values(**values))
    await session.commit()


async def settle(
    session: AsyncSession,
    job_id: uuid.UUID,
    state: JobState,
    *,
    only_from: Sequence[JobState] = (*LIVE, *WAITING),
    holder: str = "",
    **values: Any,
) -> bool:
    """End or suspend the job. A finished job stays as it finished.

    ``holder`` is the runner that worked on it. Its word counts only while it has the job.
    """
    if state in FINISHED:
        values["finished_at"] = datetime.now(UTC)
    if "activity" in values:
        values["activity"] = str(values["activity"])[:300]
    changed = await session.execute(
        update(Job)
        .where(
            Job.id == job_id, Job.state.in_(only_from), *([Job.runner == holder] if holder else [])
        )
        .values(state=state, runner="", heartbeat_at=None, **values)
        .returning(Job.id)
    )
    await session.commit()
    return changed.scalar_one_or_none() is not None


async def abandon_lost(session: AsyncSession, runner: str) -> list[uuid.UUID]:
    """Mark work whose Ray process is gone. It is not restarted: the person decides.

    Jobs held by an outside system are left alone, because they do not need Ray to run.
    """
    lost = await session.execute(
        update(Job)
        .where(
            Job.state == "running",
            Job.runner != runner,
            Job.external_system == "",
            or_(
                Job.heartbeat_at.is_(None),
                Job.heartbeat_at < datetime.now(UTC) - STALE_AFTER,
            ),
        )
        .values(
            state="interrupted",
            runner="",
            heartbeat_at=None,
            activity="Ray stopped while this was running. Its files are kept.",
        )
        .returning(Job.id)
    )
    await session.commit()
    return list(lost.scalars())


def actions(job: Job) -> list[JobAction]:
    if job.external_system == "codevisor":
        # It can end an agent but not pause one.
        return ["cancel"] if job.state in (*LIVE, *WAITING) else []
    if job.state in LIVE:
        return ["pause", "cancel"]
    if job.state in WAITING:
        return ["resume", "cancel"]
    return ["resume"] if job.state == "failed" and job.directory else []


def to_read(job: Job) -> JobRead:
    result = JobRead.model_validate(job)
    result.actions = actions(job)
    return result
