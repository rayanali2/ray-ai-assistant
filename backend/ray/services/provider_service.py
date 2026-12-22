"""The record of what each provider actually did: calls, tokens, and allowances.

Every figure here comes from a provider's own response, from its own usage report, or
from the person typing it in, and it says which. Nothing is estimated.
"""

import asyncio
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import get_settings
from ray.db.models import ProviderCall, ProviderLimit
from ray.db.session import get_sessionmaker
from ray.llm.base import CompletionRequest, LimitWindow, LLMError, LLMMessage
from ray.llm.catalog import BY_NAME, CATALOG, ProviderEntry, label_for
from ray.llm.registry import CallRecord, ProviderRegistry, get_registry, pinned_to
from ray.schemas import LimitRead, LimitWrite, ProviderRead, UsageDay, UsageRead, UsageTotals

log = structlog.get_logger()

INTERRUPTED = "stopped"
"""Recorded when the person cut a call short, which says nothing about the provider."""

_pending: set[asyncio.Task[None]] = set()


# -- writing ----------------------------------------------------------------


def remember(record: CallRecord) -> None:
    """Queue a call for the ledger. Never delays or fails the turn that made it."""
    task = asyncio.create_task(_save(record))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def settle() -> None:
    """Wait for queued writes, so a reader straight after a call sees that call."""
    while _pending:
        await asyncio.gather(*_pending, return_exceptions=True)


async def _save(record: CallRecord) -> None:
    try:
        async with get_sessionmaker()() as session:
            await record_call(session, record)
            await session.commit()
    except Exception as exc:
        log.warning("provider.ledger_write_failed", error=type(exc).__name__)


async def record_call(session: AsyncSession, record: CallRecord) -> None:
    usage = record.usage
    session.add(
        ProviderCall(
            provider=record.provider,
            purpose=record.purpose,
            model=(usage.model if usage else "")[:120],
            ok=record.ok,
            error=record.error[:300],
            input_tokens=usage.input_tokens if usage else None,
            cached_tokens=usage.cached_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            duration_ms=record.duration_ms,
            started_at=record.started_at,
        )
    )
    await _save_limits(session, record.provider, record.limits, source="reported")


async def _save_limits(
    session: AsyncSession, provider: str, windows: Iterable[LimitWindow], *, source: str
) -> None:
    now = datetime.now(UTC)
    for window in windows:
        values = {
            "label": window.label,
            "used_percent": window.used_percent,
            "resets_at": window.resets_at,
            "source": source,
            "observed_at": now,
        }
        await session.execute(
            insert(ProviderLimit)
            .values(id=uuid.uuid4(), provider=provider, key=window.key, **values)
            .on_conflict_do_update(constraint="uq_provider_limits_window", set_=values)
        )


async def set_manual_limit(session: AsyncSession, provider: str, data: LimitWrite) -> None:
    window = LimitWindow("manual", "Entered by you", data.used_percent, data.resets_at)
    await _save_limits(session, provider, [window], source="manual")
    await session.commit()


async def refresh_limits(session: AsyncSession, registry: ProviderRegistry | None = None) -> None:
    """Ask each provider that can say how much allowance is left. Spends none of it."""
    providers = registry or get_registry()
    entries = [entry for entry in CATALOG if entry.reports_limits]

    async def read(entry: ProviderEntry) -> list[LimitWindow]:
        try:
            return await providers.get(entry.name).read_limits()
        except LLMError:
            return []

    for entry, windows in zip(entries, await asyncio.gather(*map(read, entries)), strict=True):
        if entry.spends_allowance:  # Else being used up is no reason to pass it over.
            providers.note_limits(entry.name, windows)
        await _save_limits(session, entry.name, windows, source="reported")
    await session.commit()


async def verify(name: str, registry: ProviderRegistry | None = None) -> None:
    """Send one small real request. Its outcome lands in the ledger either way."""
    providers = registry or get_registry()
    request = CompletionRequest(
        messages=[LLMMessage(role="user", content="Reply with exactly one word: ready")],
        system="This is a connection check.",
    )
    with pinned_to(BY_NAME[name].name):
        try:
            await providers.complete(request, role="delegate")
        except LLMError as exc:
            log.info("provider.verify_failed", provider=name, error=str(exc))
    await settle()


# -- reading ----------------------------------------------------------------


async def list_providers(
    session: AsyncSession, registry: ProviderRegistry | None = None
) -> list[ProviderRead]:
    providers = registry or get_registry()
    latest = (
        (
            await session.execute(
                select(ProviderCall)
                .where(ProviderCall.error != INTERRUPTED)
                .distinct(ProviderCall.provider)
                .order_by(ProviderCall.provider, ProviderCall.started_at.desc())
            )
        )
        .scalars()
        .all()
    )
    last_call = {call.provider: call for call in latest}
    successes = (
        await session.execute(
            select(ProviderCall.provider, func.max(ProviderCall.started_at))
            .where(ProviderCall.ok)
            .group_by(ProviderCall.provider)
        )
    ).all()
    last_success = {row[0]: row[1] for row in successes}
    limits = await _limits(session)

    result: list[ProviderRead] = []
    for entry in CATALOG:
        model = detail = ""
        installed = True
        try:
            info = providers.get(entry.name).info()
            model, installed = info.model, info.configured or not entry.name.endswith("_cli")
            detail = info.detail
        except LLMError as exc:
            installed, detail = False, str(exc)
        call = last_call.get(entry.name)
        if not installed:
            state = "not_set_up"
        elif call is None:
            state = "untested"
        else:
            state = "connected" if call.ok else "failing"
            detail = call.error or detail
        result.append(
            ProviderRead(
                name=entry.name,
                label=entry.label,
                plan=entry.plan,
                good_at=entry.good_at,
                connect=entry.connect,
                model=(call.model if call and call.model else model),
                state=state,
                detail=detail,
                last_success_at=last_success.get(entry.name),
                projects=entry.projects,
                reports_limits=entry.reports_limits,
                reports_tokens=entry.reports_tokens,
                limits=limits.get(entry.name, []),
                allowance=entry.allowance,
                allowance_url=entry.allowance_url,
            )
        )
    return result


async def _limits(session: AsyncSession) -> dict[str, list[LimitRead]]:
    now = datetime.now(UTC)
    found: dict[str, list[LimitRead]] = {}
    for row in (await session.execute(select(ProviderLimit))).scalars():
        found.setdefault(row.provider, []).append(
            LimitRead(
                key=row.key,
                label=row.label,
                used_percent=row.used_percent,
                resets_at=row.resets_at,
                source="manual" if row.source == "manual" else "reported",
                observed_at=row.observed_at,
                expired=row.resets_at is not None and row.resets_at <= now,
            )
        )
    for windows in found.values():
        windows.sort(key=lambda window: (window.expired, -window.used_percent))
    return found


async def limits_of(session: AsyncSession, provider: str) -> list[LimitRead]:
    return (await _limits(session)).get(provider, [])


async def brief(session: AsyncSession) -> str:
    """What the answering model is told about whom else it could ask.

    Only providers that have really answered are offered.
    """
    lines: list[str] = []
    for provider in await list_providers(session):
        if provider.state != "connected":
            continue
        current = next((limit for limit in provider.limits if not limit.expired), None)
        left = (
            f"{100 - current.used_percent:.0f}% of its {current.label.lower()} allowance left"
            if current and current.source == "reported" and BY_NAME[provider.name].spends_allowance
            else "free to ask on this plan"
            if current and not BY_NAME[provider.name].spends_allowance
            else f"about {100 - current.used_percent:.0f}% left, as entered by hand"
            if current
            else "allowance unknown"
        )
        lines.append(f"- {provider.label}: {provider.good_at}. {left}.")
    return "\n".join(lines)


async def usage(session: AsyncSession, *, days: int = 7) -> UsageRead:
    zone = ZoneInfo(get_settings().user_timezone)
    today = datetime.now(zone).date()
    first = today - timedelta(days=days - 1)
    since = datetime.combine(first, time.min, tzinfo=zone)
    rows: Sequence[ProviderCall] = (
        (await session.execute(select(ProviderCall).where(ProviderCall.started_at >= since)))
        .scalars()
        .all()
    )
    calendar = {
        first + timedelta(days=n): UsageDay(day=first + timedelta(days=n), tokens={}, calls={})
        for n in range(days)
    }
    totals: dict[str, UsageTotals] = {}
    for row in rows:
        total = totals.setdefault(
            row.provider,
            UsageTotals(
                provider=row.provider,
                label=label_for(row.provider),
                calls=0,
                failed=0,
                input_tokens=0,
                cached_tokens=0,
                output_tokens=0,
                uncounted_calls=0,
            ),
        )
        total.calls += 1
        total.failed += 0 if row.ok or row.error == INTERRUPTED else 1
        total.input_tokens += row.input_tokens or 0
        total.cached_tokens += row.cached_tokens or 0
        total.output_tokens += row.output_tokens or 0
        total.uncounted_calls += 1 if row.ok and row.input_tokens is None else 0
        day = calendar.get(row.started_at.astimezone(zone).date())
        if day is not None:
            day.calls[row.provider] = day.calls.get(row.provider, 0) + 1
            spent = (row.input_tokens or 0) + (row.output_tokens or 0)
            if spent:
                day.tokens[row.provider] = day.tokens.get(row.provider, 0) + spent
    return UsageRead(
        days=list(calendar.values()),
        providers=sorted(
            totals.values(), key=lambda t: t.input_tokens + t.output_tokens, reverse=True
        ),
    )
