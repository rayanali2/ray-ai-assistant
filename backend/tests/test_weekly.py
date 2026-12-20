"""When expiring allowance may be spent. No clock, database or provider is involved."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from ray.domain.weekly import (
    Decision,
    Reading,
    Situation,
    decide,
    expected_left,
    kept,
    must_stop,
)
from ray.domain.work import NightPolicy, Policy

TORONTO = ZoneInfo("America/Toronto")
CODEX = "codex_cli"


def local(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=TORONTO)  # type: ignore[misc,arg-type]


WEDNESDAY_NIGHT = local(2026, 11, 18, 23, 30)
RESET = local(2026, 11, 19, 4, 0)


def policy(**night: object) -> Policy:
    return Policy(night=NightPolicy.model_validate({"enabled": True, **night}))


def situation(
    now: datetime = WEDNESDAY_NIGHT,
    reset: datetime | None = RESET,
    *,
    left: float = 60,
    age: float = 2,
    short_left: float = 80,
    reported: bool = True,
    **values: object,
) -> Situation:
    seen = now - timedelta(minutes=age)
    defaults: dict[str, object] = {
        "week": Reading(left, reset, seen, reported),
        "short": Reading(short_left, now + timedelta(hours=3), seen, reported),
        "idle": timedelta(hours=1),
        "task_ready": True,
    }
    return Situation(now=now, zone=TORONTO, **(defaults | values))  # type: ignore[arg-type]


def refused(decision: Decision, words: str) -> bool:
    return not decision.allowed and any(words in reason for reason in decision.reasons)


def test_a_run_may_start_in_the_last_hours_of_the_week() -> None:
    decision = decide(policy(), CODEX, situation())
    assert (decision.allowed, decision.reasons) == (True, ())
    assert decision.cutoff == WEDNESDAY_NIGHT + timedelta(minutes=90)


def test_it_is_off_until_the_person_turns_it_on() -> None:
    assert refused(decide(Policy(), CODEX, situation()), "turned off")


def test_every_reason_is_given_at_once() -> None:
    noon = local(2026, 11, 16, 12, 0)
    at = situation(noon, left=3, short_left=4, idle=timedelta(minutes=1), task_ready=False)
    decision = decide(policy(paused=True), "grok_cli", replace(at, other_live=True))
    assert len(decision.reasons) == 9
    assert not decision.allowed


# -- short and weekly windows ------------------------------------------------


def test_a_five_hour_reset_is_not_a_weekly_reset() -> None:
    soon = WEDNESDAY_NIGHT + timedelta(hours=2)
    at = situation(
        reset=WEDNESDAY_NIGHT + timedelta(days=3),
        short=Reading(90, soon, WEDNESDAY_NIGHT),
    )
    assert refused(decide(policy(), CODEX, at), "weekly reset is 3 days away")
    assert refused(decide(policy(), CODEX, replace(at, week=None)), "weekly allowance is unknown")


def test_an_empty_five_hour_window_blocks_a_full_week() -> None:
    assert refused(decide(policy(), CODEX, situation(short_left=10)), "five-hour allowance is left")
    assert decide(policy(), CODEX, situation(short_left=11)).allowed


def test_an_unknown_five_hour_window_blocks() -> None:
    assert refused(decide(policy(), CODEX, situation(short=None)), "five-hour allowance is unknown")


def test_an_ended_five_hour_window_is_full_only_if_the_week_was_just_read() -> None:
    ended = Reading(2, WEDNESDAY_NIGHT - timedelta(hours=1), WEDNESDAY_NIGHT - timedelta(hours=4))
    decision = decide(policy(), CODEX, situation(short=ended))
    assert (decision.allowed, decision.short_left) == (True, 100)
    assert not decide(policy(), CODEX, situation(short=ended, age=60)).allowed
    typed = replace(ended, reported=False)
    assert not decide(policy(), CODEX, situation(short=typed)).allowed


# -- whose reset, and when ---------------------------------------------------


@pytest.mark.parametrize("day", range(7))
def test_any_day_can_be_reset_day(day: int) -> None:
    now = local(2026, 11, 16, 23, 0) + timedelta(days=day)
    assert decide(policy(), CODEX, situation(now, now + timedelta(hours=4))).allowed


def test_the_lead_window_is_exact() -> None:
    reset = WEDNESDAY_NIGHT + timedelta(hours=6)
    assert decide(policy(), CODEX, situation(reset=reset)).allowed
    later = situation(reset=reset + timedelta(minutes=1))
    assert refused(decide(policy(), CODEX, later), "last 6 hours")
    assert decide(policy(lead_hours=12), CODEX, later).allowed


def test_nothing_starts_just_before_the_reset() -> None:
    close = situation(reset=WEDNESDAY_NIGHT + timedelta(minutes=10))
    assert refused(decide(policy(), CODEX, close), "too close")
    short = situation(reset=WEDNESDAY_NIGHT + timedelta(minutes=14))
    assert refused(decide(policy(), CODEX, short), "Less than 5 minutes")


def test_the_cutoff_is_before_the_reset() -> None:
    reset = WEDNESDAY_NIGHT + timedelta(minutes=40)
    assert decide(policy(), CODEX, situation(reset=reset)).cutoff == reset - timedelta(minutes=10)


def test_the_new_week_is_never_spent() -> None:
    """Minute by minute through a reset: nothing starts until the next week is ending."""
    start = RESET - timedelta(minutes=10)
    starts = []
    for minute in range(0, 7 * 24 * 60, 5):
        now = start + timedelta(minutes=minute)
        reset = RESET if now < RESET else RESET + timedelta(days=7)
        if decide(policy(), CODEX, situation(now, reset, left=100)).allowed:
            starts.append(now)
    assert starts
    assert min(starts) >= RESET + timedelta(days=7, hours=-6)


def test_a_reading_from_before_the_reset_does_not_survive_it() -> None:
    assert refused(
        decide(policy(), CODEX, situation(RESET + timedelta(minutes=3), RESET)), "has reset since"
    )


def test_an_impossible_reset_is_not_believed() -> None:
    far = situation(reset=WEDNESDAY_NIGHT + timedelta(days=9))
    assert refused(decide(policy(), CODEX, far), "cannot be right")


# -- weekdays, weekends and clock changes -------------------------------------


def test_weekday_working_hours_are_left_alone() -> None:
    for hour, allowed in ((7, True), (8, False), (14, False), (21, False), (22, True)):
        now = local(2026, 11, 18, hour, 0)
        at = situation(now, now + timedelta(hours=3))
        assert decide(policy(), CODEX, at).allowed is allowed, hour


def test_at_the_weekend_being_away_is_enough() -> None:
    saturday = local(2026, 11, 21, 14, 0)
    at = situation(saturday, saturday + timedelta(hours=3))
    assert decide(policy(), CODEX, at).allowed
    assert refused(decide(policy(), CODEX, replace(at, idle=timedelta(minutes=44))), "were active")


def test_the_weekend_does_not_bring_an_early_start() -> None:
    saturday = local(2026, 11, 21, 3, 0)
    at = situation(saturday, local(2026, 11, 22, 20, 0), left=95)
    assert refused(decide(policy(), CODEX, at), "weekly reset")


def test_friday_night_counts_as_a_weekday_night() -> None:
    evening = local(2026, 11, 20, 21, 0)
    assert not decide(policy(), CODEX, situation(evening, evening + timedelta(hours=3))).allowed
    later = local(2026, 11, 20, 22, 0)
    assert decide(policy(), CODEX, situation(later, later + timedelta(hours=3))).allowed


def test_quiet_hours_follow_the_persons_timezone() -> None:
    # 03:00 UTC on Thursday is still 22:00 on Wednesday in Toronto.
    now = datetime(2026, 11, 19, 3, 0, tzinfo=UTC)
    assert decide(policy(), CODEX, situation(now, now + timedelta(hours=3))).allowed
    earlier = now - timedelta(hours=1)
    assert not decide(policy(), CODEX, situation(earlier, earlier + timedelta(hours=3))).allowed


def test_quiet_hours_within_one_day() -> None:
    daytime = policy(quiet_from=time(9), quiet_until=time(17))
    noon = local(2026, 11, 18, 12, 0)
    assert decide(daytime, CODEX, situation(noon, noon + timedelta(hours=2))).allowed
    assert not decide(daytime, CODEX, situation()).allowed


@pytest.mark.parametrize(
    ("now", "reset", "hours"),
    [
        # Clocks go back on 1 November 2026: 22:30 to 04:00 is six and a half hours.
        (local(2026, 10, 31, 22, 30), local(2026, 11, 1, 4, 0), 6.5),
        # They go forward on 14 March 2027: 22:30 to 05:00 is five and a half.
        (local(2027, 3, 13, 22, 30), local(2027, 3, 14, 5, 0), 5.5),
    ],
)
def test_a_clock_change_does_not_move_the_window(
    now: datetime, reset: datetime, hours: float
) -> None:
    decision = decide(policy(max_minutes=360), CODEX, situation(now, reset))
    assert decision.allowed is (hours <= 6)
    assert decision.cutoff is not None
    assert decision.cutoff <= reset.astimezone(UTC) - timedelta(minutes=10)


# -- what is not known ---------------------------------------------------------


def test_old_typed_or_missing_readings_are_unknown() -> None:
    assert refused(decide(policy(), CODEX, situation(age=21)), "too old")
    assert decide(policy(), CODEX, situation(age=20)).allowed
    assert refused(decide(policy(), CODEX, situation(reported=False)), "typed in")
    assert refused(decide(policy(), CODEX, situation(reset=None)), "reset time is unknown")
    assert refused(decide(policy(), CODEX, situation(week=None)), "unknown")
    assert refused(decide(policy(), CODEX, situation(age=-5)), "too old")


def test_an_unknown_idle_time_means_someone_may_be_there() -> None:
    assert refused(decide(policy(), CODEX, situation(idle=None)), "cannot tell")


def test_one_run_at_a_time_and_only_with_work() -> None:
    assert refused(decide(policy(), CODEX, situation(other_live=True)), "Another")
    assert refused(decide(policy(), CODEX, situation(task_ready=False)), "No approved task")


# -- how much is kept ------------------------------------------------------------


def test_the_reserve_is_let_go_only_as_the_week_runs_out() -> None:
    p = policy()
    floors = [
        kept(p, CODEX, RESET, RESET - timedelta(minutes=minutes))
        for minutes in (3000, 360, 185, 10, 0)
    ]
    assert floors == [20, 20, 12.5, 5, 5]


def test_what_is_kept_can_be_set_per_account() -> None:
    p = policy(release={CODEX: 15})
    assert kept(p, CODEX, RESET, RESET) == 15
    assert kept(p, "claude_cli", RESET, RESET) == 5
    assert kept(policy(release={CODEX: 40}), CODEX, RESET, RESET - timedelta(days=2)) == 40


def test_a_week_down_to_its_reserve_is_left_alone() -> None:
    assert refused(decide(policy(), CODEX, situation(left=12)), "kept for you")


# -- a run the person started ------------------------------------------------------


def test_a_manual_run_skips_the_schedule_and_nothing_else() -> None:
    noon = local(2026, 11, 16, 12, 0)
    until = noon + timedelta(minutes=30)
    busy = situation(noon, noon + timedelta(days=2), idle=timedelta(0))
    decision = decide(Policy(), CODEX, busy, manual_until=until)
    assert (decision.allowed, decision.cutoff) == (True, until)
    for change, words in (
        ({"left": 20.0}, "kept for you"),
        ({"age": 30}, "too old"),
        ({"reported": False}, "typed in"),
        ({"short_left": 5}, "five-hour"),
    ):
        at = situation(noon, noon + timedelta(days=2), **change)  # type: ignore[arg-type]
        assert refused(decide(Policy(), CODEX, at, manual_until=until), words)
    paused = policy(paused=True)
    assert refused(decide(paused, CODEX, busy, manual_until=until), "paused")


def test_a_manual_run_still_stops_before_the_reset() -> None:
    reset = WEDNESDAY_NIGHT + timedelta(minutes=30)
    decision = decide(
        policy(), CODEX, situation(reset=reset), manual_until=WEDNESDAY_NIGHT + timedelta(hours=3)
    )
    assert decision.cutoff == reset - timedelta(minutes=10)


# -- while it runs --------------------------------------------------------------------


def stopping(at: Situation, p: Policy | None = None, *, manual: bool = False) -> str:
    return must_stop(
        p or policy(),
        CODEX,
        at,
        started=WEDNESDAY_NIGHT,
        cutoff=WEDNESDAY_NIGHT + timedelta(minutes=90),
        resets_at=RESET,
        manual=manual,
    )


LATER = WEDNESDAY_NIGHT + timedelta(minutes=30)


def test_a_run_goes_on_while_nothing_changes() -> None:
    assert stopping(situation(LATER)) == ""


def test_it_stops_when_the_person_comes_back() -> None:
    back = situation(LATER, idle=timedelta(seconds=3))
    assert stopping(back) == "You came back."
    assert stopping(back, manual=True) == ""


def test_it_stops_when_paused_or_turned_off() -> None:
    assert "paused" in stopping(situation(LATER), policy(paused=True))
    assert "paused" in stopping(situation(LATER), policy(paused=True), manual=True)
    assert "turned off" in stopping(situation(LATER), Policy())
    assert "no longer set" in stopping(situation(LATER), policy(providers=["claude_cli"]))


def test_it_stops_at_the_cutoff() -> None:
    assert "cutoff" in stopping(situation(WEDNESDAY_NIGHT + timedelta(minutes=90)))


def test_it_stops_at_the_reserve_of_either_window() -> None:
    assert "week's allowance" in stopping(situation(LATER, left=6))
    assert "five-hour" in stopping(situation(LATER, short_left=10))


def test_it_stops_when_the_week_starts_again_or_the_reading_goes_stale() -> None:
    assert "changed" in stopping(situation(LATER, RESET + timedelta(days=7), left=100))
    assert stopping(situation(LATER, RESET + timedelta(minutes=2))) == ""
    assert "confirmed" in stopping(situation(LATER, age=25))
    assert "confirmed" in stopping(situation(LATER, week=None))


def test_a_projection_follows_the_pace_so_far() -> None:
    halfway = Reading(70, RESET, RESET - timedelta(days=3.5))
    assert expected_left(halfway, RESET - timedelta(days=3.5)) == pytest.approx(40)
    assert expected_left(halfway, RESET - timedelta(days=6.5)) is None
    assert expected_left(Reading(10, RESET, RESET), RESET - timedelta(days=5)) == 0
