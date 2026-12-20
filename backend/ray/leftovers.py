"""Ends what a Ray that died left running, so two programs never change the same files.

Each program that can change files is written down when it starts and crossed off when it
ends. Whatever is still written down when Ray starts again was left behind.
"""

import asyncio
import contextlib
import os
import signal
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import structlog

from ray.config import get_settings

log = structlog.get_logger()


def _folder() -> Path:
    return get_settings().data_dir / "running"


def _started(pid: int) -> str:
    """When this process began. Ids are used again, so an id alone proves nothing."""
    asked = subprocess.run(
        ["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10
    )
    return asked.stdout.strip()


@contextmanager
def noted(pid: int) -> Iterator[None]:
    """Keep the leader of a process group on record for as long as it runs."""
    record = _folder() / str(pid)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(_started(pid))
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            record.unlink(missing_ok=True)


def _end() -> int:
    ended = 0
    for record in _folder().glob("*"):
        if not record.name.isdigit():
            continue
        pid, started = int(record.name), record.read_text().strip()
        if started and _started(pid) == started:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)
                ended += 1
        record.unlink(missing_ok=True)
    return ended


async def end() -> None:
    """Called once, before any job can go on."""
    if ended := await asyncio.to_thread(_end):
        log.warning("leftovers.ended", count=ended)
