"""The person's routing and allowance decisions, kept with their other settings.

Nothing in Ray writes these on its own. A model may suggest a change; only a request
from the person, or their approval, makes one.
"""

import uuid
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from ray.db.models import User
from ray.domain.work import Policy
from ray.llm.catalog import BY_NAME
from ray.schemas import LimitRead
from ray.services.errors import ServiceError

WEEK = "Week"
SHORT = "Five-hour session"


async def read(session: AsyncSession, user_id: uuid.UUID) -> Policy:
    user = await session.get(User, user_id)
    stored = (user.settings or {}).get("policy", {}) if user else {}
    try:
        return Policy.model_validate(stored)
    except ValidationError:
        # A hand-edited mistake must not stop Ray answering. Defaults are the safe side:
        # unattended work is off and the reserves are in place.
        return Policy()


async def write(session: AsyncSession, user_id: uuid.UUID, policy: Policy) -> Policy:
    named = {route.provider for route in policy.routes.values()}
    named |= set(policy.reserves) | set(policy.alternates) | set(policy.night.providers)
    named |= {name for names in policy.alternates.values() for name in names}
    unknown = sorted(named - set(BY_NAME))
    if unknown:
        raise ServiceError(f"Unknown provider: {', '.join(unknown)}.")
    user = await session.get(User, user_id)
    if user is None:
        raise ServiceError("No user.")
    user.settings = {**(user.settings or {}), "policy": policy.model_dump(mode="json")}
    await session.commit()
    return policy


def week(limits: list[LimitRead]) -> LimitRead | None:
    return next((limit for limit in limits if limit.label == WEEK), None)


def short(limits: list[LimitRead]) -> LimitRead | None:
    return next((limit for limit in limits if limit.label == SHORT), None)


def shortfall(
    policy: Policy,
    provider: str,
    limits: list[LimitRead],
    *,
    now: datetime | None = None,
    fresh_for: timedelta = timedelta(hours=6),
) -> tuple[str, datetime | None]:
    """Why background work should leave this account alone, and until when.

    Empty when it may go ahead. An allowance nobody can read is not a reason to refuse
    work the person asked for; it is a reason for *unattended* work to refuse, and the
    night policy checks that separately.
    """
    now = now or datetime.now(UTC)
    for limit, reserve in (
        (week(limits), policy.reserves.get(provider, 0.0)),
        (short(limits), policy.short_reserve),
    ):
        if limit is None or limit.expired or now - limit.observed_at > fresh_for:
            continue
        left = 100 - limit.used_percent
        if left <= reserve:
            return (
                f"{left:.0f}% of its {limit.label.lower()} allowance is left and "
                f"{reserve:.0f}% is kept for you",
                limit.resets_at,
            )
    return "", None
