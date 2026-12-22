"""What is left of the Devin quota, read from Devin's own ``/usage`` screen.

``/usage`` is the one documented place where Devin for Terminal shows it, and it exists
only on the interactive screen. So this opens that screen where nobody sees it, asks, and
reads the two lines. No model is called and no sign-in is touched. If the lines are not
there exactly as expected, there is no reading: a number is never guessed.
"""

import contextlib
import fcntl
import os
import pty
import re
import select
import signal
import struct
import subprocess
import termios
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

from ray.leftovers import noted
from ray.llm.base import LimitWindow

SECONDS = 25.0
_LABELS = {"Daily": "Day", "Weekly": "Week"}
_FORWARD = re.compile(r"\x1b\[(\d*)C")
_CODES = re.compile(
    r"\x1b\[[0-9;?<>=]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()=>][0-9AB]?"
)
_LINE = re.compile(
    r"\b(Daily|Weekly)[ ■□▪▫█░▒▓]*(\d{1,3}(?:\.\d+)?)% used(?: · resets in ((?:\d+[dhm] ?)+))?"
)
_UNITS = {"d": "days", "h": "hours", "m": "minutes"}


def plain(screen: str) -> str:
    return _CODES.sub("", _FORWARD.sub(lambda skip: " " * int(skip[1] or 1), screen))


def parse(screen: str, now: datetime) -> list[LimitWindow]:
    found: dict[str, LimitWindow] = {}
    for name, used, resets in _LINE.findall(plain(screen)):
        parts = {_UNITS[unit]: int(n) for n, unit in re.findall(r"(\d+)([dhm])", resets)}
        found[name] = LimitWindow(
            key=name.lower(),
            label=_LABELS[name],
            used_percent=min(float(used), 100.0),
            resets_at=now + timedelta(**parts) if parts else None,
        )
    return list(found.values())


def read(command: Sequence[str], cwd: str, environment: Mapping[str, str]) -> list[LimitWindow]:
    """Blocks for a few seconds, so it is run in a thread."""
    ours, theirs = pty.openpty()
    fcntl.ioctl(theirs, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 120, 0, 0))
    process = subprocess.Popen(
        command, stdin=theirs, stdout=theirs, stderr=theirs, cwd=cwd, start_new_session=True,
        env={**environment, "TERM": "xterm-256color"},
    )  # fmt: skip
    os.close(theirs)
    screen, asked_at = "", 0.0
    deadline = time.monotonic() + SECONDS
    try:
        with noted(process.pid):
            while time.monotonic() < deadline and process.poll() is None:
                if select.select([ours], [], [], 0.2)[0]:
                    data = os.read(ours, 65_536)
                    # Two questions a terminal answers, which it would wait for.
                    if b"\x1b[6n" in data:
                        os.write(ours, b"\x1b[1;1R")
                    if b"\x1b[c" in data:
                        os.write(ours, b"\x1b[?62;c")
                    screen += data.decode(errors="replace")
                    continue
                # The screen has come to rest.
                if not asked_at and "❭" in screen:
                    os.write(ours, b"/usage")
                    time.sleep(0.5)
                    os.write(ours, b"\r")
                    asked_at, screen = time.monotonic(), ""
                elif asked_at and (windows := parse(screen, datetime.now(UTC))):
                    return windows
    except OSError:
        pass  # It closed its screen.
    finally:
        for ending in (signal.SIGTERM, signal.SIGKILL):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, ending)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(3)
                break
        os.close(ours)
    return []
