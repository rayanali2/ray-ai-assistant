"""Days and times follow the computer Ray runs on, not UTC."""

from pathlib import Path

import pytest

from ray.config import Settings, machine_timezone


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("usr/share/zoneinfo/America/Toronto", "America/Toronto"),
        ("var/db/timezone/tz/2026a/zoneinfo/Asia/Karachi", "Asia/Karachi"),
        ("usr/share/zoneinfo/Not/AZone", "UTC"),
        ("etc/somewhere-else", "UTC"),
    ],
)
def test_the_computers_timezone_is_read_from_its_own_link(
    tmp_path: Path, target: str, expected: str
) -> None:
    file = tmp_path / target
    file.parent.mkdir(parents=True)
    file.touch()
    link = tmp_path / "localtime"
    link.symlink_to(file)
    assert machine_timezone(link) == expected


def test_a_timezone_set_by_the_owner_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RAY_USER_TIMEZONE", raising=False)
    assert Settings(_env_file=None).user_timezone == machine_timezone()
    monkeypatch.setenv("RAY_USER_TIMEZONE", "Asia/Tokyo")
    assert Settings(_env_file=None).user_timezone == "Asia/Tokyo"
