"""Delegated work is durable, held by one process at a time, and stoppable."""

import asyncio
import os
import signal
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from ray import leftovers
from ray.core.jobs import Handler, JobRunner, Outcome, Work
from ray.db.session import get_sessionmaker
from ray.integrations import sandbox
from ray.services import job_service
from ray.services.errors import ServiceError


async def make(session: AsyncSession, user_id: uuid.UUID, key: str = "k", **values: Any) -> Any:
    job, _ = await job_service.create(
        session,
        user_id,
        kind="project",
        title="Fix the parser",
        request="fix it",
        key=key,
        **values,
    )
    return job


async def reread(job_id: uuid.UUID) -> Any:
    async with get_sessionmaker()() as session:
        return await job_service.get(session, job_id)


async def test_the_same_request_is_one_job(session: AsyncSession, user_id: uuid.UUID) -> None:
    first, new = await job_service.create(
        session, user_id, kind="project", title="a", request="a", key="same"
    )
    second, again = await job_service.create(
        session, user_id, kind="project", title="a", request="a", key="same"
    )
    assert (new, again) == (True, False)
    assert first.id == second.id


async def test_only_one_process_can_take_a_job(session: AsyncSession, user_id: uuid.UUID) -> None:
    job = await make(session, user_id)

    async def take(name: str) -> bool:
        async with get_sessionmaker()() as own:
            return await job_service.claim(own, job.id, name)

    assert sorted(await asyncio.gather(*(take(f"p{n}") for n in range(6)))) == [False] * 5 + [True]


async def test_a_job_runs_and_keeps_its_evidence(session: AsyncSession, user_id: uuid.UUID) -> None:
    job = await make(session, user_id)
    runner = JobRunner()

    async def work(work: Work) -> Outcome:
        await work.say("Reading")
        return Outcome("done", "Finished", result="It works", evidence={"checks": [1]})

    runner.register("project", Handler(work))
    runner.start(job.id)
    runner.start(job.id)
    await runner.wait(job.id)
    after = await reread(job.id)
    assert (after.state, after.result, after.evidence) == ("done", "It works", {"checks": [1]})
    assert after.attempts == 1
    assert after.finished_at is not None


async def test_pause_stops_the_work_and_resume_goes_on(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await make(session, user_id)
    runner = JobRunner()
    seen: list[bool] = []
    began, stopped = asyncio.Event(), asyncio.Event()

    async def work(work: Work) -> Outcome:
        seen.append(work.resuming)
        began.set()
        if not work.resuming:
            try:
                await asyncio.sleep(60)
            finally:
                stopped.set()
        return Outcome("done", "Finished")

    runner.register("project", Handler(work))
    runner.start(job.id)
    await began.wait()
    await runner.act(user_id, job.id, "pause")
    assert stopped.is_set()
    assert (await reread(job.id)).state == "paused"
    await runner.act(user_id, job.id, "resume")
    await runner.wait(job.id)
    assert (await reread(job.id)).state == "done"
    assert seen == [False, True]


async def test_a_cancelled_job_cannot_be_finished_later(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await make(session, user_id)
    runner = JobRunner()
    await runner.act(user_id, job.id, "cancel")
    assert not await job_service.settle(session, job.id, "done")
    assert (await reread(job.id)).state == "cancelled"
    with pytest.raises(ServiceError):
        await runner.act(user_id, job.id, "resume")


async def test_work_lost_in_a_crash_is_marked_and_not_restarted(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await make(session, user_id)
    held = await make(session, user_id, key="held")
    outside = await make(session, user_id, key="outside", external_system="firstmate")
    for each in (job, held, outside):
        await job_service.claim(session, each.id, "a process that died")
    old = datetime.now(UTC) - timedelta(minutes=5)
    for each in (job, outside):
        await job_service.note(session, each.id, heartbeat_at=old)

    await JobRunner().recover()
    assert (await reread(job.id)).state == "interrupted"
    assert (await reread(held.id)).state == "running", "another live process still has it"
    assert (await reread(outside.id)).state == "running", "FirstMate does not need Ray to run"


async def test_draining_suspends_work_and_refuses_more(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await make(session, user_id)
    runner = JobRunner()
    began = asyncio.Event()

    async def work(_: Work) -> Outcome:
        began.set()
        await asyncio.sleep(60)
        return Outcome("done", "")

    runner.register("project", Handler(work))
    runner.start(job.id)
    await began.wait()
    await runner.drain()
    assert (await reread(job.id)).state == "interrupted"
    with pytest.raises(ServiceError):
        runner.start(job.id)


async def test_a_crash_in_a_handler_is_a_failed_job(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await make(session, user_id)
    runner = JobRunner()

    async def work(_: Work) -> Outcome:
        raise KeyError("oops")

    runner.register("project", Handler(work))
    runner.start(job.id)
    await runner.wait(job.id)
    after = await reread(job.id)
    assert after.state == "failed"
    assert "KeyError" in after.error


async def test_the_companion_shows_work_but_never_its_contents(
    auth_client: AsyncClient, session: AsyncSession, user_id: uuid.UUID
) -> None:
    await job_service.create(
        session, user_id, kind="project", title="Fix the parser", request="SECRET WORDS", key="c"
    )
    response = await auth_client.get("/companion")
    assert response.status_code == 200
    assert "SECRET WORDS" not in response.text
    [job] = response.json()["jobs"]
    assert job["title"] == "Fix the parser"
    assert job["actions"] == ["pause", "cancel"]


async def test_the_companion_never_calls_unread_work_working(
    auth_client: AsyncClient, session: AsyncSession, user_id: uuid.UUID
) -> None:
    job, _ = await job_service.create(
        session, user_id, kind="firstmate", title="T", request="", key="f",
        external_system="firstmate",
    )  # fmt: skip

    async def seen(**evidence: object) -> str:
        await job_service.note(
            session, job.id, state="running", external_id="note", evidence=evidence
        )
        return str((await auth_client.get("/companion")).json()["jobs"][0]["state"])

    assert await seen() == "queued"
    stuck = {"id": "a", "state": "needs_you", "detail": "asks whether it may use a folder"}
    assert await seen(acknowledged=True, tasks=[stuck]) == "needs_you"
    assert await seen(acknowledged=True, tasks=[{"id": "a", "state": "working"}]) == "running"


async def test_the_policy_is_read_changed_and_checked(auth_client: AsyncClient) -> None:
    policy = (await auth_client.get("/policy")).json()
    assert policy["reserves"]["codex_cli"] == 20
    assert policy["night"]["enabled"] is False
    policy["reserves"]["codex_cli"] = 35
    assert (await auth_client.put("/policy", json=policy)).status_code == 200
    assert (await auth_client.get("/policy")).json()["reserves"]["codex_cli"] == 35
    policy["routes"]["code"]["provider"] = "nobody"
    assert (await auth_client.put("/policy", json=policy)).status_code == 422
    policy["night"]["lead_hours"] = 48
    assert (await auth_client.put("/policy", json=policy)).status_code == 422


@pytest.mark.parametrize("path", ["/jobs", "/companion", "/policy"])
async def test_work_needs_the_token(client: AsyncClient, path: str) -> None:
    assert (await client.get(path)).status_code == 401


async def test_a_worker_that_lost_its_job_cannot_decide_how_it_ended(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await make(session, user_id)
    assert await job_service.claim(session, job.id, "second")
    assert not await job_service.settle(session, job.id, "done", holder="first")
    assert (await reread(job.id)).state == "running"
    assert await job_service.settle(session, job.id, "done", holder="second")


async def test_accepted_work_that_never_began_is_started(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    job = await make(session, user_id)
    part = await make(session, user_id, key="part", parent_id=job.id)
    assert await job_service.due(session) == []
    await session.execute(sa.text("update jobs set updated_at = now() - interval '1 hour'"))
    await session.commit()
    assert await job_service.due(session) == [job.id]
    assert part.id not in await job_service.due(session)


async def test_work_that_has_not_stopped_is_not_said_to_have(
    session: AsyncSession, user_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await make(session, user_id)
    runner, started, release = JobRunner(), asyncio.Event(), asyncio.Event()

    async def stubborn(_: Work) -> Outcome:
        started.set()
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                continue
        return Outcome("done", "Finished")

    runner.register("project", Handler(stubborn))
    runner.start(job.id)
    await started.wait()
    wait = asyncio.wait
    monkeypatch.setattr(asyncio, "wait", lambda tasks, timeout=None: wait(tasks, timeout=0.1))
    with pytest.raises(ServiceError, match="has not yet"):
        await runner.act(user_id, job.id, "pause")
    assert (await reread(job.id)).state == "running"
    release.set()
    monkeypatch.undo()
    await runner.wait(job.id)
    # It got to the end before it heard, so that is what is recorded.
    assert (await reread(job.id)).state == "done"


@pytest.mark.skipif(bool(os.environ.get(sandbox.NESTED)), reason="ps is not for the sandbox")
def test_programs_a_dead_ray_left_are_ended() -> None:
    process = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    other = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    try:
        with leftovers.noted(process.pid), leftovers.noted(other.pid):
            # The id was given to another program since.
            (leftovers._folder() / str(other.pid)).write_text("Mon Jan  1 00:00:00 2024")
            assert leftovers._end() == 1
        assert process.wait(timeout=5) == -signal.SIGKILL
        assert other.poll() is None
    finally:
        os.killpg(other.pid, signal.SIGKILL)
        other.wait()


async def test_the_job_that_fits_the_request_is_the_one_meant(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    old = await make(session, user_id, key="old")
    new = await make(session, user_id, key="new")
    for job in (old, new):
        await job_service.settle(session, job.id, "done")
    found = await job_service.find(session, user_id, "parser", lambda job: job.id == old.id)
    assert found.id == old.id
    with pytest.raises(ServiceError, match="More than one"):
        await job_service.find(session, user_id, "parser")
