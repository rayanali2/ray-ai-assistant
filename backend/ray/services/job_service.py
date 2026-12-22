"""The durable record of delegated work.

A job has one owner at a time. Taking it is a single conditional UPDATE, so two Ray
processes, or a double click, cannot both start it.
"""

import hashlib
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import cast as sql_cast
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from ray.db.models import Job
from ray.domain.work import FINISHED, LIVE, WAITING, JobAction, JobKind, JobStage, JobState
from ray.llm.catalog import label_for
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


@dataclass(frozen=True)
class Here:
    """Where something is being talked about. What "it" means is looked for here first."""

    conversation_id: uuid.UUID | None = None
    workspace_id: uuid.UUID | None = None

    def nearest(self, jobs: Sequence[Job]) -> list[Job]:
        """The jobs of this conversation, or else of this workspace, latest first."""
        latest = sorted(jobs, key=lambda job: job.created_at, reverse=True)
        said_here = [j for j in latest if self.conversation_id == j.conversation_id]
        if self.conversation_id and said_here:
            return said_here
        return (
            [j for j in latest if self.workspace_id == j.workspace_id] if self.workspace_id else []
        )


_REFERS = frozenset(
    "a agent agents all an and are any by did do doing far firstmate for going he her him how in is"
    " it its job jobs last latest me my of on one ones our she still task that the their them they"
    " thing things this those to us was we were what where who work worker workers yes you your"
    " codevisor mate first previous current just discussed started running status project".split()
)
"""Words that point at a job without naming it."""


def refers(words: str) -> bool:
    """Whether these words name nothing, so that the conversation decides what is meant."""
    return all(word in _REFERS for word in re.findall(r"[a-z0-9]+", words.lower()))


async def find(
    session: AsyncSession,
    user_id: uuid.UUID,
    words: str,
    fits: Callable[[Job], bool] | None = None,
    here: Here | None = None,
) -> Job:
    """The one job someone means by a few words, or an id.

    ``fits`` says which jobs the request could be about. They are looked at first.
    ``here`` is the conversation: "it" is the work this conversation is about, never just
    the latest work anywhere.
    """
    jobs = await recent(session, user_id, limit=50)
    wanted = words.strip().lower()
    if here is not None and refers(wanted):
        near = [j for j in here.nearest(jobs) if fits is None or fits(j)]
        # A plan is asked about as a plan. "Did they start?" is about the work.
        near = [j for j in near if j.kind != "plan" or j.contract.get("started")] or near
        if near:
            return next((j for j in near if j.state not in FINISHED), near[0])
        words = wanted = ""
    matches = [j for j in jobs if str(j.id).startswith(wanted)] if len(wanted) >= 6 else []
    if not matches:
        terms = [term for term in wanted.split() if len(term) > 2]
        matches = [j for j in jobs if terms and all(t in j.title.lower() for t in terms)]
    if fits is not None:
        matches = [j for j in matches or jobs if fits(j)] or matches
    # A plan and the work it led to often share their words. The work is what is meant.
    matches = [j for j in matches if j.kind != "plan"] or matches
    unfinished = [j for j in matches if j.state not in FINISHED]
    chosen = unfinished or matches
    if not words.strip():
        chosen = [j for j in jobs if j.state not in FINISHED]
    if len(chosen) == 1:
        return chosen[0]
    if not chosen:
        titles = "; ".join(j.title for j in here.nearest(jobs)[:4]) if here else ""
        raise ServiceError(
            f"No job matches {words!r}." + (f" In this conversation: {titles}." if titles else "")
        )
    raise ServiceError("More than one job matches: " + "; ".join(j.title for j in chosen[:5]) + ".")


async def plan_jobs(session: AsyncSession, user_id: uuid.UUID) -> Sequence[Job]:
    """Include old plans even when the recent jobs list has filled up."""
    stmt = (
        select(Job)
        .where(Job.user_id == user_id, Job.kind == "plan")
        .order_by(Job.created_at.desc(), Job.id.desc())
    )
    return (await session.scalars(stmt)).all()


async def find_plan(
    session: AsyncSession, user_id: uuid.UUID, words: str = "", here: Here | None = None
) -> Job:
    """The plan someone means. "It" is this conversation's plan, then this workspace's.

    Only when neither has one is it the latest plan of all, and never a cancelled one.
    """
    wanted = re.sub(r"^(?:the|my|our|this|that) ", "", words.strip().casefold())
    try:
        plan_id = uuid.UUID(wanted)
    except ValueError:
        jobs = await plan_jobs(session, user_id)
        if wanted in _THE_PLAN:
            alive = [j for j in jobs if j.state != "cancelled"]
            if here and (near := here.nearest(alive)):
                return near[0]
            if here and here.workspace_id:
                # Another workspace's plan is about something else. It has to be named.
                alive = [j for j in alive if j.workspace_id is None]
            if alive:
                return alive[0]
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


_THE_PLAN = frozenset(
    (
        *("", "latest", "it", "that", "this", "plan", "latest plan", "same plan"),
        *("current plan", "saved plan", "last plan", "previous plan", "same", "same one"),
    )
)


def says_what(request: str) -> bool:
    """Whether a message names the work. "Yes, do it" can be about anything."""
    return len(request.split()) > 5


async def under_way(
    session: AsyncSession,
    user_id: uuid.UUID,
    kind: JobKind,
    project: str,
    title: str,
    request: str,
    before: datetime,
) -> Job | None:
    """The same work, if it was already asked for in an earlier turn and has not ended."""
    stmt = select(Job).where(
        Job.user_id == user_id, Job.kind == kind, Job.state.not_in(FINISHED), Job.kind != "plan"
    )
    for job in (await session.execute(stmt)).scalars():
        same = " ".join(title.lower().split()) == job.title.lower() or (
            job.created_at < before
            and says_what(request)
            and request.strip() == job.request.strip()
        )
        if same and str(job.contract.get("project") or "") == project:
            return job
    return None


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


async def stopping(session: AsyncSession) -> list[uuid.UUID]:
    """Paused and cancelled work that an outside system has not yet confirmed."""
    rows = await session.execute(
        select(Job).where(Job.state.in_(("paused", "cancelled")), Job.evidence.has_key("stopping"))
    )
    return [job.id for job in rows.scalars() if not job.evidence["stopping"].get("gave_up")]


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


async def observe(session: AsyncSession, job_id: uuid.UUID, seen: dict[str, Any]) -> None:
    """Add what was just seen to the evidence of a job that is still open.

    Only these facts change. Whoever wrote something else meanwhile keeps it.
    """
    await session.execute(
        update(Job)
        .where(Job.id == job_id, Job.state.not_in(FINISHED))
        .values(evidence=Job.evidence.op("||")(sql_cast(seen, JSONB)))
    )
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
    if job.kind == "plan" and stage(job) in ("draft", "approved"):
        # Nothing runs yet. It is started from the plan itself, where its tasks can be read.
        return ["cancel"]
    if job.external_system == "codevisor":
        # It can end an agent but not pause one.
        return ["cancel"] if job.state in (*LIVE, *WAITING) else []
    if job.state in LIVE:
        return ["pause", "cancel"]
    if job.state in WAITING:
        return ["resume", "cancel"]
    return ["resume"] if job.state == "failed" and job.directory else []


# -- what is really happening ---------------------------------------------------


@dataclass(frozen=True)
class Worker:
    """Someone outside Ray who has a part of a job, as their own coordinator reports it."""

    name: str
    by: str
    state: str
    doing: str
    told_to: str = ""


_IDLE_WORKER = frozenset(
    ("done", "failed", "unknown", "paused", "parked", "blocked", "needs_you", "stopped")
)


def workers(job: Job) -> list[Worker]:
    rows = job.evidence.get("tasks")
    prefix = f"ray-{job.id.hex[:8]}-"
    return [
        Worker(
            name=str(row.get("id") or "").removeprefix(prefix),
            by=str(row.get("by") or ""),
            state=str(row.get("state") or "unknown"),
            doing=" ".join(str(row.get("detail") or "").split()),
            told_to=str(row.get("about") or ""),
        )
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict)
    ]


def found(job: Job) -> str:
    """What came back so far: the result, or the reports of workers that have finished."""
    if job.result:
        return job.result
    reports = job.evidence.get("reports")
    return (
        "\n\n".join(f"{name}:\n{text}" for name, text in reports.items())
        if isinstance(reports, dict)
        else ""
    )


def stage(job: Job) -> JobStage:
    """How far the job has come, from what was recorded, never from what was intended."""
    if job.state in ("done", "failed", "cancelled", "paused", "interrupted"):
        return cast(JobStage, job.state)
    if job.kind == "plan" and not (job.contract.get("started") or "making" in job.contract):
        return "approved" if job.contract.get("approved") else "draft"
    if job.state == "needs_you" and not job.evidence.get("waiting_for"):
        return "waiting"
    if job.external_system:
        if any(worker.state not in _IDLE_WORKER for worker in workers(job)):
            return "working"
        if any(worker.state == "needs_you" for worker in workers(job)):
            return "waiting"
        if job.evidence.get("acknowledged") or workers(job):
            return "acknowledged"
        return "submitted" if job.external_id else "queued"
    return "working" if job.state == "running" else "queued"


def _who(job: Job) -> str:
    names = {"firstmate": "FirstMate", "codevisor": "Codevisor"}
    return names.get(job.external_system) or (
        label_for(str(job.route["provider"])) if job.route.get("provider") else "Ray"
    )


def standing(job: Job) -> str:
    """One or two plain sentences that are true of the job right now."""
    at, who = stage(job), _who(job)
    if at in ("paused", "cancelled") and job.evidence.get("stopping"):
        live = [w.name for w in workers(job) if w.state not in ("done", "failed")]
        return (
            f"{'Paused' if at == 'paused' else 'Cancelled'}, but {who} has not confirmed it yet. "
            + (f"Ray is still stopping {', '.join(live)}." if live else "Ray keeps checking.")
            if not job.evidence["stopping"].get("gave_up")
            else f"Ray called it off, but {who} never confirmed. Look at its window."
        )
    if at == "working" and job.external_system and workers(job):
        busy = [w for w in workers(job) if w.state not in _IDLE_WORKER]
        rest = [w for w in workers(job) if w.state in _IDLE_WORKER]
        said = f"{len(busy)} worker{'s' if len(busy) != 1 else ''} running: " + "; ".join(
            w.name + (f" ({w.by})" if w.by else "") + (f", {w.doing}" if w.doing else "")
            for w in busy
        )
        return said + (
            ". "
            + ", ".join(
                f"{w.name} {w.doing}"
                if w.state in ("needs_you", "stopped") and w.doing
                else f"{w.name} is {w.state}"
                for w in rest
            )
            if rest
            else ""
        )
    if at == "waiting" and (stuck := [w for w in workers(job) if w.state == "needs_you"]):
        return "Not working. " + " ".join(f"{w.name} {w.doing}." for w in stuck)
    if at == "acknowledged" and workers(job):
        ended = ", ".join(
            f"{w.name} {w.doing}" if w.state == "stopped" and w.doing else f"{w.name} is {w.state}"
            for w in workers(job)
        )
        return f"No worker is running now: {ended}. {who} has not given its result yet."
    return (
        {
            "draft": "A draft. Nothing has been started.",
            "approved": "Approved, but not started.",
            "queued": f"Not started yet. It is waiting for {who}.",
            "submitted": f"{who} was sent it but has not read it yet, so nobody is working on it."
            + (f" {job.activity}" if job.activity else ""),
            "acknowledged": f"{who} has read it. No worker is running yet."
            + (f" {job.activity}" if job.activity else ""),
            "working": job.activity or f"{who} is working on it.",
            "waiting": job.activity or "It is waiting for you.",
        }.get(at)
        or job.activity
        or str(at).capitalize()
    )


def to_read(job: Job) -> JobRead:
    result = JobRead.model_validate(job)
    result.actions = actions(job)
    result.stage = stage(job)
    result.standing = standing(job)
    return result
