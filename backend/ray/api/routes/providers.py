"""AI accounts: what is connected, what is left, and what has been used (ADR-0018)."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ray.db.session import get_session
from ray.llm.catalog import BY_NAME
from ray.schemas import LimitWrite, ProviderRead, UsageRead
from ray.services import provider_service

router = APIRouter(prefix="/providers", tags=["providers"])


def _known(name: str) -> str:
    if name not in BY_NAME:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown provider")
    return name


@router.get("", response_model=list[ProviderRead])
async def list_providers(session: AsyncSession = Depends(get_session)) -> list[ProviderRead]:
    return await provider_service.list_providers(session)


@router.get("/usage", response_model=UsageRead)
async def read_usage(
    days: int = Query(default=7, ge=1, le=90), session: AsyncSession = Depends(get_session)
) -> UsageRead:
    return await provider_service.usage(session, days=days)


@router.post("/limits/refresh", response_model=list[ProviderRead])
async def refresh_limits(session: AsyncSession = Depends(get_session)) -> list[ProviderRead]:
    """Read the remaining allowances. This spends none of them."""
    await provider_service.refresh_limits(session)
    return await provider_service.list_providers(session)


@router.post("/{name}/verify", response_model=ProviderRead)
async def verify(
    name: str = Depends(_known), session: AsyncSession = Depends(get_session)
) -> ProviderRead:
    """Send one small real request and report what happened."""
    await provider_service.verify(name)
    providers = await provider_service.list_providers(session)
    return next(provider for provider in providers if provider.name == name)


@router.put("/{name}/limit", response_model=ProviderRead)
async def set_limit(
    data: LimitWrite, name: str = Depends(_known), session: AsyncSession = Depends(get_session)
) -> ProviderRead:
    """Record an allowance the person read off the provider's own site."""
    if BY_NAME[name].reports_limits:
        raise HTTPException(status.HTTP_409_CONFLICT, "This provider reports its own limits")
    await provider_service.set_manual_limit(session, name, data)
    providers = await provider_service.list_providers(session)
    return next(provider for provider in providers if provider.name == name)
