"""Carries out delegated work in the background, one lease per job.

A request returns as soon as the work is accepted. The job's row says who holds it, so
closing the window loses nothing, and a Ray that crashed mid-way leaves a job marked
*interrupted* with its files where they were, never one that silently starts again.
"""

import asyncio
import contextlib
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy.exc import SQLAlchemyError

from ray import leftovers
from ray.db.session import get_sessionmaker
from ray.domain.work import JobAction, JobState
from ray.llm.registry import pinned_to, watching
from ray.services import job_service
from ray.services.errors import RayError, ServiceError

log = structlog.get_logger()

BEAT_SECONDS = 20


@dataclass(frozen=True)
class Outcome:
    """How a handler's work ended, and the facts that show it."""

    state: JobState
    activity: str
    result: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    error: str = ""


class Work:
    """What a handler is given: the job as it was claimed, and a way to report."""

    def __init__(self, job: Any, resuming: bool) -> None:
        self.id: uuid.UUID = job.id
        self.user_id: uuid.UUID = job.user_id
        self.kind: str = job.kind
        self.title: str = job.title
        self.request: str = job.request
        self.contract: dict[str, Any] = dict(job.contract)
        self.route: dict[str, Any] = dict(job.route)
        self.directory: str = job.directory
        self.branch: str = job.branch
        self.evidence: dict[str, Any] = dict(job.evidence)
        self.external_id: str = job.external_id
        self.resuming = resuming

    async def say(self, activity: str, **values: Any) -> None:
        async with get_sessionmaker()() as session:
            await job_service.note(session, self.id, activity=activity, **values)


@dataclass(frozen=True)
class Handler:
    """Does one kind of work. Cancelling ``run`` must stop everything it started."""

    run: Callable[[Work], Awaitable[Outcome]]
    stop: Callable[[uuid.UUID, JobAction], Awaitable[None]] | None = None
    """Passes a pause or cancel on to an outside system that does the work itself."""
    see: Callable[[uuid.UUID], Awaitable[None]] | None = None
    """Stays with that until the outside system has really stopped."""


class JobRunner:
    def __init__(self) -> None:
        self.name = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.handlers: dict[str, Handler] = {}
        self.draining = False
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._asked: dict[uuid.UUID, JobState] = {}
        self._held: set[uuid.UUID] = set()
        """Being paused or cancelled right now, so nothing takes them up again meanwhile."""
        self._stopping: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._news = asyncio.Event()
        self._outside: set[uuid.UUID] = set()
        """Jobs that go on without Ray. Stopping Ray only stops it from watching."""

    def register(self, kind: str, handler: Handler) -> None:
        self.handlers[kind] = handler

    @property
    def running(self) -> tuple[uuid.UUID, ...]:
        return tuple(self._tasks)

    def start(self, job_id: uuid.UUID) -> None:
        """Begin, or go on with, a job. Harmless if it is already under way."""
        if self.draining:
            raise ServiceError("Ray is about to restart, so it is not starting new work.")
        if job_id in self._tasks or job_id in self._held:
            return
        task = asyncio.create_task(self._carry_out(job_id))
        self._tasks[job_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job_id, None))

    async def wait(self, job_id: uuid.UUID) -> None:
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait({task})

    async def changed(self, *, seconds: float) -> None:
        """Wait until some job ends or stops, or the time is up."""
        self._news.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._news.wait(), seconds)

    async def tick(self) -> None:
        """Go on with what can. Called every minute."""
        if self.draining:
            return
        async with get_sessionmaker()() as session:
            due = await job_service.due(session)
            stopping = [
                (job_id, (await job_service.get(session, job_id)).kind)
                for job_id in await job_service.stopping(session)
            ]
        for job_id in due:
            self.start(job_id)
        for job_id, kind in stopping:
            self._see_it_stop(job_id, kind)

    def _see_it_stop(self, job_id: uuid.UUID, kind: str) -> None:
        handler = self.handlers.get(kind)
        if handler is None or handler.see is None or job_id in self._stopping or self.draining:
            return
        see = handler.see

        async def watch() -> None:
            try:
                await see(job_id)
            except RayError as exc:  # The next tick tries again.
                log.warning("job.stop_unconfirmed", job_id=str(job_id), error=str(exc))

        task = asyncio.create_task(watch())
        self._stopping[job_id] = task
        task.add_done_callback(lambda _: self._stopping.pop(job_id, None))

    async def act(self, user_id: uuid.UUID, job_id: uuid.UUID, action: JobAction) -> None:
        async with get_sessionmaker()() as session:
            job = await job_service.get(session, job_id, user_id)
            if action == "resume" and job.kind == "plan" and not job.contract.get("started"):
                raise ServiceError("This plan has not been approved. Ask Ray to start it.")
            if action not in job_service.actions(job):
                raise ServiceError(
                    f"This job is {job.state.replace('_', ' ')}, so it cannot {action}."
                )
            handler = self.handlers.get(job.kind)
        if action == "resume":
            async with get_sessionmaker()() as session:
                if job.state == "failed":
                    await job_service.settle(
                        session, job_id, "queued", only_from=("failed",), activity="Trying again"
                    )
                # A plan goes on with the parts of it that stopped.
                stopped = [
                    part.id
                    for part in await job_service.children(session, job_id)
                    if part.attempts and "resume" in job_service.actions(part)
                ]
            for part_id in stopped:
                await self.act(user_id, part_id, "resume")
            self.start(job_id)
            return
        state: JobState = "paused" if action == "pause" else "cancelled"
        stop = handler.stop if handler else None
        self._held.add(job_id)
        try:
            task = self._tasks.get(job_id)
            if task is not None:
                # Whoever follows it goes first. It would see its workers stop and send them on.
                self._asked[job_id] = "queued" if stop else state
                task.cancel()
                _, still = await asyncio.wait({task}, timeout=15)
                if still:
                    # It is recorded as stopped when it really has, in _carry_out.
                    raise ServiceError(
                        "It was told to stop but has not yet. Look again in a minute."
                    )
            if stop:
                await stop(job_id, action)
        except ServiceError:
            self._held.discard(job_id)
            if task is not None and stop:
                self.start(job_id)  # It goes on, so it is followed again.
            raise
        finally:
            self._held.discard(job_id)
        async with get_sessionmaker()() as session:
            await job_service.settle(session, job_id, state, activity=_STOPPED[state])
            parts = [
                part.id
                for part in await job_service.children(session, job_id)
                if action in job_service.actions(part)
            ]
        self._see_it_stop(job_id, job.kind)
        for part_id in parts:
            await self.act(user_id, part_id, action)
        self._news.set()

    async def drain(self) -> None:
        """Stop taking work and suspend what is running, keeping its files."""
        self.draining = True
        for watching_stop in list(self._stopping.values()):
            watching_stop.cancel()
        for job_id, task in list(self._tasks.items()):
            self._asked.setdefault(job_id, "queued" if job_id in self._outside else "interrupted")
            task.cancel()
        if self._tasks:
            await asyncio.wait(set(self._tasks.values()), timeout=15)

    async def recover(self) -> None:
        await leftovers.end()
        async with get_sessionmaker()() as session:
            for job_id in await job_service.abandon_lost(session, self.name):
                log.info("job.interrupted", job_id=str(job_id))
        await self.tick()

    async def _carry_out(self, job_id: uuid.UUID) -> None:
        async with get_sessionmaker()() as session:
            before = await job_service.get(session, job_id)
            resuming = before.attempts > 0
            if not await job_service.claim(session, job_id, self.name):
                return
            job = await job_service.get(session, job_id)
            work = Work(job, resuming)
            if job.external_system:
                self._outside.add(job_id)
        worker = asyncio.create_task(self._handle(work))
        beats = asyncio.create_task(self._keep(job_id, worker))
        outcome: Outcome | None = None
        try:
            outcome = await worker
        except asyncio.CancelledError:
            if not worker.done():
                worker.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await worker
            state = self._asked.pop(job_id, "interrupted")
            outcome = Outcome(state, _STOPPED.get(state, ""))
        finally:
            beats.cancel()
            if outcome is not None:
                await asyncio.shield(self._settle(work, outcome))
            self._asked.pop(job_id, None)

    async def _handle(self, work: Work) -> Outcome:
        handler = self.handlers.get(work.kind)
        if handler is None:
            return Outcome("failed", "Ray no longer does this kind of work.")
        try:
            # A job outlives the turn that asked for it, so it must not report to that
            # turn's stream or inherit the provider chosen for it.
            with watching(None), pinned_to(None):
                return await handler.run(work)
        except RayError as exc:
            return Outcome("failed", str(exc), error=str(exc))
        except Exception as exc:
            log.exception("job.crashed", job_id=str(work.id))
            return Outcome(
                "failed", "Something in Ray broke.", error=f"{type(exc).__name__}: {exc}"
            )

    async def _keep(self, job_id: uuid.UUID, worker: "asyncio.Task[Outcome]") -> None:
        held = time.monotonic()
        while True:
            await asyncio.sleep(BEAT_SECONDS)
            try:
                async with get_sessionmaker()() as session:
                    mine = await job_service.beat(session, job_id, self.name)
            except (OSError, SQLAlchemyError) as exc:
                log.warning("job.beat_failed", job_id=str(job_id), error=type(exc).__name__)
                # After this long someone else may take it, so this one must let go first.
                mine = time.monotonic() - held < job_service.STALE_AFTER.total_seconds() / 2
            else:
                held = time.monotonic()
            if not mine:
                worker.cancel()
                return

    async def _settle(self, work: Work, outcome: Outcome) -> None:
        values: dict[str, Any] = {"activity": outcome.activity, "error": outcome.error}
        if outcome.result:
            values["result"] = outcome.result
        if outcome.evidence:
            values["evidence"] = outcome.evidence
        async with get_sessionmaker()() as session:
            await job_service.settle(session, work.id, outcome.state, holder=self.name, **values)
        self._news.set()
        log.info("job.settled", job_id=str(work.id), kind=work.kind, state=outcome.state)


_STOPPED: dict[JobState, str] = {
    "paused": "Paused. Its files are kept.",
    "cancelled": "Cancelled. Any files it changed are kept on its branch.",
    "interrupted": "Ray stopped while this was running. Its files are kept.",
}

_runner: JobRunner | None = None


def get_runner() -> JobRunner:
    global _runner
    if _runner is None:
        _runner = JobRunner()
        _install_handlers(_runner)
    return _runner


def _install_handlers(runner: JobRunner) -> None:
    # Here, because each of them also starts jobs.
    from ray.core import engineering, night, plans, work

    runner.register("project", Handler(work.change_project))
    runner.register(night.KIND, Handler(night.carry_out))
    runner.register("repair", Handler(work.change_project))
    runner.register("plan", Handler(lambda job: plans.carry_out(job, runner)))
    runner.register(
        "firstmate",
        Handler(engineering.follow_firstmate, engineering.stop_firstmate, engineering.see_it_stop),
    )
    runner.register("codevisor", Handler(engineering.follow_codevisor, engineering.stop_codevisor))


def dispose_runner() -> None:
    global _runner
    _runner = None
