"""Whether unattended work may spend allowance that is about to expire.

Pure decisions: everything is passed in, the time included, and nothing is read or
started here. Anything unknown is a reason to refuse.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ray.domain.work import Policy

DEFAULT_RELEASE = 5.0
"""Percent of the week left unspent even in the last hours, unless the person says."""
LEAST_MINUTES = 5
"""Less time than this is not worth starting an agent for."""
RESET_JITTER = timedelta(minutes=5)
"""Providers round the reset they report. A larger difference means it really moved."""
_WEEK = timedelta(days=7, minutes=5)
_SATURDAY = 5


@dataclass(frozen=True)
class Reading:
    """One allowance window, as last read."""

    left: float
    """Percent not yet used."""
    resets_at: datetime | None
    observed_at: datetime
    reported: bool = True
    """The provider said so. False when a person typed it in."""


@dataclass(frozen=True)
class Situation:
    """What is true right now."""

    now: datetime
    zone: ZoneInfo
    week: Reading | None = None
    short: Reading | None = None
    idle: timedelta | None = None
    """Since the person last touched this computer or spoke to Ray."""
    task_ready: bool = False
    other_live: bool = False


@dataclass(frozen=True)
class Decision:
    """Whether a run may start, until when, and every reason it may not."""

    allowed: bool
    reasons: tuple[str, ...]
    cutoff: datetime | None = None
    resets_at: datetime | None = None
    week_left: float | None = None
    short_left: float | None = None
    keep: float = 0.0
    """Percent of the week that must still be left when the run stops."""


def decide(
    policy: Policy, provider: str, at: Situation, *, manual_until: datetime | None = None
) -> Decision:
    """May a run start now?

    ``manual_until`` is the cutoff of a run the person started themselves. It skips the
    schedule (switch, lead window, quiet hours, idleness) and nothing else.
    """
    night = policy.night
    now = at.now.astimezone(UTC)
    manual = manual_until is not None
    reasons: list[str] = []
    if not manual and not night.enabled:
        reasons.append("Unattended work is turned off.")
    if night.paused:
        reasons.append("You paused unattended work.")
    if provider not in night.providers:
        reasons.append("This account is not set for unattended work.")

    doubts = _doubts(policy, at.week, now, "weekly")
    reasons += doubts
    resets_at = at.week.resets_at if at.week and not doubts else None
    if resets_at is not None:
        remaining = resets_at - now
        if remaining > _WEEK:
            reasons.append("The weekly reset is more than a week away, so it cannot be right.")
        elif remaining <= timedelta(minutes=night.stop_minutes):
            reasons.append("It is too close to the weekly reset to start.")
        elif not manual and remaining > timedelta(hours=night.lead_hours):
            reasons.append(
                f"The weekly reset is {_span(remaining)} away. Runs begin in the last "
                f"{night.lead_hours:g} hours."
            )

    if not manual:
        if not _quiet(policy, at):
            reasons.append(
                f"On weekdays runs begin between {night.quiet_from:%H:%M} "
                f"and {night.quiet_until:%H:%M}."
            )
        if at.idle is None:
            reasons.append("Ray cannot tell whether you are using this computer.")
        elif at.idle < timedelta(minutes=night.idle_minutes):
            reasons.append(
                f"You were active {_span(at.idle)} ago. Runs wait for {night.idle_minutes} minutes."
            )

    keep = kept(policy, provider, resets_at, now)
    if at.week and resets_at is not None and at.week.left <= keep:
        reasons.append(
            f"{at.week.left:.0f}% of the week is left and {keep:.0f}% is kept for you right now."
        )
    reasons += _short_doubts(policy, at, now)
    if not at.task_ready:
        reasons.append("No approved task is waiting.")
    if at.other_live:
        reasons.append("Another unattended run is under way.")

    cutoff = None
    if resets_at is not None:
        ends = [
            now + timedelta(minutes=night.max_minutes),
            resets_at - timedelta(minutes=night.stop_minutes),
        ]
        if manual_until is not None:
            ends.append(manual_until)
        cutoff = min(end.astimezone(UTC) for end in ends)
        if not reasons and cutoff - now < timedelta(minutes=LEAST_MINUTES):
            reasons.append(f"Less than {LEAST_MINUTES} minutes are left before it must stop.")
    return Decision(
        allowed=not reasons,
        reasons=tuple(reasons),
        cutoff=cutoff,
        resets_at=resets_at,
        week_left=at.week.left if at.week else None,
        short_left=_short_left(policy, at, now),
        keep=keep,
    )


def must_stop(
    policy: Policy,
    provider: str,
    at: Situation,
    *,
    started: datetime,
    cutoff: datetime,
    resets_at: datetime,
    manual: bool = False,
) -> str:
    """Why a run under way must end now. Empty while it may go on."""
    now = at.now.astimezone(UTC)
    if now >= cutoff.astimezone(UTC):
        return "It reached its cutoff."
    if policy.night.paused:
        return "You paused unattended work."
    if not manual and not policy.night.enabled:
        return "Unattended work was turned off."
    if provider not in policy.night.providers:
        return "This account is no longer set for unattended work."
    # Time since the last touch only grows while nobody is there.
    if not manual and at.idle is not None and at.idle + timedelta(seconds=5) < now - started:
        return "You came back."
    # Looked at first: a window that has started again also looks like plenty is left.
    if at.week and at.week.resets_at and abs(at.week.resets_at - resets_at) > RESET_JITTER:
        return "The weekly reset time changed."
    if _doubts(policy, at.week, now, "weekly"):
        return "The weekly allowance can no longer be confirmed."
    if at.week and at.week.left <= kept(policy, provider, resets_at, now):
        return "The week's allowance is down to what is kept for you."
    if _short_doubts(policy, at, now):
        return "The five-hour allowance is down to what is kept for you, or unknown."
    return ""


def kept(policy: Policy, provider: str, resets_at: datetime | None, now: datetime) -> float:
    """Percent of the week to leave alone at this moment.

    The everyday reserve holds until the last hours. From there it falls steadily to the
    release floor, so allowance is let go only as it comes closer to expiring.
    """
    night = policy.night
    floor = night.release.get(provider, DEFAULT_RELEASE)
    reserve = max(policy.reserves.get(provider, 0.0), floor)
    if resets_at is None:
        return reserve
    stop = timedelta(minutes=night.stop_minutes)
    span = timedelta(hours=night.lead_hours) - stop
    share = (resets_at - now - stop) / span
    return floor + (reserve - floor) * min(max(share, 0.0), 1.0)


def expected_left(reading: Reading, now: datetime) -> float | None:
    """A projection, not a reading: what would be left at the reset if the rest of the week
    went like the part that is over. None in the first day, when that says little."""
    if reading.resets_at is None or reading.resets_at <= now:
        return None
    elapsed = timedelta(days=7) - (reading.resets_at - now)
    if elapsed < timedelta(days=1):
        return None
    return max(100 - (100 - reading.left) * (timedelta(days=7) / elapsed), 0.0)


def _doubts(policy: Policy, reading: Reading | None, now: datetime, name: str) -> list[str]:
    """Why a reading cannot be relied on."""
    if reading is None:
        return [f"The {name} allowance is unknown."]
    if not reading.reported:
        return [f"The {name} allowance was typed in, not reported by the provider."]
    if reading.resets_at is None:
        return [f"The {name} reset time is unknown."]
    if reading.resets_at <= now:
        return [f"The {name} window has reset since it was last read."]
    age = now - reading.observed_at
    if not -timedelta(minutes=1) <= age <= timedelta(minutes=policy.night.fresh_minutes):
        return [f"The {name} allowance was last read {_span(abs(age))} ago, which is too old."]
    return []


def _short_left(policy: Policy, at: Situation, now: datetime) -> float | None:
    """A five-hour window starts with its first use. One that ended, with none reported
    since in an otherwise fresh reading, has not been started again and is full."""
    short = at.short
    if short is None:
        return None
    ended = short.reported and short.resets_at is not None and short.resets_at <= now
    if ended and not _doubts(policy, at.week, now, "weekly"):
        return 100.0
    return None if _doubts(policy, short, now, "five-hour") else short.left


def _short_doubts(policy: Policy, at: Situation, now: datetime) -> list[str]:
    left = _short_left(policy, at, now)
    if left is None:
        return _doubts(policy, at.short, now, "five-hour")
    if left <= policy.short_reserve:
        return [
            f"{left:.0f}% of the five-hour allowance is left and "
            f"{policy.short_reserve:.0f}% is kept for you."
        ]
    return []


def _quiet(policy: Policy, at: Situation) -> bool:
    local = at.now.astimezone(at.zone)
    if local.weekday() >= _SATURDAY:
        return True
    start, end, clock = policy.night.quiet_from, policy.night.quiet_until, local.time()
    if start <= end:
        return start <= clock < end
    return clock >= start or clock < end


def _span(span: timedelta) -> str:
    minutes = round(span.total_seconds() / 60)
    if minutes < 120:
        return f"{minutes} minutes"
    hours = round(minutes / 60)
    return f"{hours} hours" if hours < 48 else f"{round(hours / 24)} days"
