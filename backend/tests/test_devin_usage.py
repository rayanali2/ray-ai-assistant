"""Devin's quota is read from its own screen, or not at all."""

import stat
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ray.config import get_settings
from ray.llm.catalog import BY_NAME
from ray.llm.providers import devin_usage
from ray.llm.providers.devin_cli import DevinCLIProvider

NOW = datetime(2026, 1, 2, 12, tzinfo=UTC)
SCREEN = (
    "\x1b[2K\x1b[1mUsage\x1b[0m\r\n"
    " \x1b[36mDaily\x1b[3C■■□\x1b[0m  42% used · resets in 22h 13m\r\n"
    " Weekly  ■■■■■■  100% used · resets in 4d 22h\r\n"
)


def test_both_quotas_are_read_with_their_reset() -> None:
    day, week = devin_usage.parse(SCREEN, NOW)
    assert (day.label, day.used_percent, day.resets_at) == (
        "Day", 42.0, NOW + timedelta(hours=22, minutes=13),
    )  # fmt: skip
    assert (week.label, week.used_percent, week.resets_at) == (
        "Week", 100.0, NOW + timedelta(days=4, hours=22),
    )  # fmt: skip


@pytest.mark.parametrize("screen", ["", "Fetching usage…", "Daily 58% remaining", "12% used"])
def test_anything_else_is_no_reading(screen: str) -> None:
    assert devin_usage.parse(screen, NOW) == []


async def test_the_screen_is_asked_and_closed(tmp_path: Path) -> None:
    program = tmp_path / "devin"
    program.write_text(
        f"#!{sys.executable}\n"
        "import sys, time\n"
        "print('❭ Ask Devin', flush=True)\n"
        "assert sys.stdin.readline().strip() == '/usage'\n"
        "print(' Daily  ■■  7% used · resets in 3h 0m', flush=True)\n"
        "time.sleep(60)\n"
    )
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    limits = await DevinCLIProvider(binary=str(program)).read_limits()
    assert [(limit.key, limit.used_percent) for limit in limits] == [("daily", 7.0)]
    assert not list((get_settings().data_dir / "running").glob("*"))


async def test_a_devin_that_shows_nothing_gives_no_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(devin_usage, "SECONDS", 1.0)
    program = tmp_path / "devin"
    program.write_text(f"#!{sys.executable}\nimport time\nprint('❭', flush=True)\ntime.sleep(60)\n")
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    assert await DevinCLIProvider(binary=str(program)).read_limits() == []


def test_a_used_up_quota_does_not_keep_ray_from_its_free_model() -> None:
    assert BY_NAME["devin_cli"].reports_limits
    assert not BY_NAME["devin_cli"].spends_allowance
