"""Running an outside command, and finding it when Ray was started without the shell's PATH."""

import asyncio
import contextlib
import os
import shutil
from dataclasses import dataclass

from ray.services.errors import ServiceError

_HOMEBREW = ("/opt/homebrew/bin", "/usr/local/bin")


@dataclass(frozen=True)
class Output:
    code: int
    out: str
    err: str


def find(name: str) -> str | None:
    """The command's path. Ray started from the desktop app has a short PATH."""
    found = shutil.which(name)
    if found:
        return os.path.abspath(found)
    for folder in _HOMEBREW:
        path = os.path.join(folder, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def environment(**extra: str) -> dict[str, str]:
    """The person's environment without Ray's own settings, which hold its secrets."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith("RAY_")}
    return kept | extra


async def run(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    seconds: float = 30,
) -> Output:
    """Run it to the end. A command that does not finish in time is killed."""
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=env or environment(),
            cwd=cwd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise ServiceError(f"Could not start {argv[0]}: {exc.strerror or exc}.") from exc
    try:
        async with asyncio.timeout(seconds):
            out, err = await process.communicate()
    except TimeoutError as exc:
        raise ServiceError(f"{os.path.basename(argv[0])} did not finish in time.") from exc
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    return Output(
        process.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")
    )
