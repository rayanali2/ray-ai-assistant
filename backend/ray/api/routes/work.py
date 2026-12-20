"""Delegated work, workspaces, the person's policy, and what the companion shows."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from ray.core.jobs import get_runner
from ray.db.session import get_session
from ray.domain.work import JobAction, Policy
from ray.schemas import CompanionRead, JobRead
from ray.security.auth import get_current_user_id
from ray.services import companion_service, job_service, policy_service
from ray.services.errors import ServiceError

router = APIRouter(tags=["work"])


def _refused(exc: ServiceError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(exc))


@router.get("/companion", response_model=CompanionRead)
async def companion(
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_session),
) -> CompanionRead:
    return await companion_service.read(session, user_id)


@router.get("/jobs", response_model=list[JobRead])
async def list_jobs(
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_session),
) -> list[JobRead]:
    return [job_service.to_read(job) for job in await job_service.recent(session, user_id)]


@router.get("/jobs/{job_id}", response_model=JobRead)
async def get_job(
    job_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_session),
) -> JobRead:
    try:
        return job_service.to_read(await job_service.get(session, job_id, user_id))
    except ServiceError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.post("/jobs/{job_id}/{action}", response_model=JobRead)
async def act_on_job(
    job_id: uuid.UUID,
    action: JobAction,
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_session),
) -> JobRead:
    """Pause, go on with, or cancel. Work already done stays on its branch."""
    try:
        await get_runner().act(user_id, job_id, action)
        return job_service.to_read(await job_service.get(session, job_id, user_id))
    except ServiceError as exc:
        raise _refused(exc) from exc


@router.post("/system/drain", status_code=status.HTTP_202_ACCEPTED)
async def drain(_: uuid.UUID = Depends(get_current_user_id)) -> dict[str, int]:
    """Suspend running work before a restart. Called by ``scripts/ray release``."""
    held = len(get_runner().running)
    await get_runner().drain()
    return {"suspended": held}


@router.get("/policy", response_model=Policy)
async def read_policy(
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_session),
) -> Policy:
    return await policy_service.read(session, user_id)


@router.put("/policy", response_model=Policy)
async def write_policy(
    policy: Policy,
    user_id: uuid.UUID = Depends(get_current_user_id),
    session: AsyncSession = Depends(get_session),
) -> Policy:
    try:
        return await policy_service.write(session, user_id, policy)
    except ServiceError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
