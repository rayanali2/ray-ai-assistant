"""Delegated work is durable, held by one process at a time, and stoppable."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from ray.core.jobs import Handler, JobRunner, Outcome, Work
from ray.db.session import get_sessionmaker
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
