"""Ray's own code, log and releases, seen from the running Ray.

The switch to another version is made by ``scripts/ray-release``, which runs outside this
process and can bring back the version before. Here it is only started and read.
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ray.services import secret_scan
from ray.services.errors import ServiceError

ROOT = Path(__file__).resolve().parents[3]
NAME = "Ray"
MAX_ERRORS = 12
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
_PROBLEM = re.compile(
    r"\[(?:warning|error|critical)\s*\]|\"level\": ?\"(?:warning|error|critical)\""
    r"|^\w*(?:Error|Exception)\b"
)


@dataclass(frozen=True)
class Release:
    phase: str
    """active, returned, activating, returning, or empty when there never was one."""
    revision: str
    reason: str
    job: str


def repository() -> Path:
    """The repository this Ray runs from, also when it runs from a worktree of it."""
    link = ROOT / ".git"
    if link.is_dir():
        return ROOT
    if link.is_file():
        inside = Path(link.read_text().strip().removeprefix("gitdir: "))
        if inside.parent.name == "worktrees":
            return inside.parents[2]
    raise ServiceError("This Ray does not run from a git checkout, so it cannot change itself.")


def revision() -> str:
    """The exact version that is running, which a repair has to start from."""
    done = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise ServiceError("This Ray does not run from a git checkout, so it cannot change itself.")
    return done.stdout.strip()


def recent_errors(known: list[str]) -> list[str]:
    """The last different problems in Ray's log, without anything that looks secret."""
    log = ROOT / ".ray" / "ray.log"
    try:
        with log.open("rb") as file:
            file.seek(0, os.SEEK_END)
            file.seek(max(0, file.tell() - 400_000))
            lines = file.read().decode(errors="replace").splitlines()
    except OSError:
        return []
    found: dict[str, str] = {}
    for line in lines:
        plain = _COLOUR.sub("", line).strip()[:400]
        if not _PROBLEM.search(plain) or secret_scan.find(plain, known):
            continue
        # The same problem with another time or id is the same problem.
        key = re.sub(r"[0-9a-f-]{8,}|\d+", "", plain)
        found.pop(key, None)
        found[key] = plain
    return list(found.values())[-MAX_ERRORS:]


def release() -> Release:
    try:
        state = json.loads((ROOT / ".ray" / "release.json").read_text())
        return Release(
            phase=str(state.get("phase", "")),
            revision=str(state.get("candidate", "")),
            reason=str(state.get("reason", "")),
            job=str(state.get("job", "")),
        )
    except (OSError, ValueError, AttributeError):
        return Release("", "", "", "")


async def can_follow(commit: str) -> bool:
    """Whether a version contains everything the running one does."""
    process = await asyncio.create_subprocess_exec(
        "git", "-C", str(ROOT), "merge-base", "--is-ancestor", revision(), commit,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    return await process.wait() == 0


def switch(*arguments: str) -> None:
    """Start the release command as a process of its own. It outlives this one, which it
    is about to stop."""
    if not (ROOT / ".git").exists() or not (ROOT / ".ray" / "pids").is_file():
        raise ServiceError(
            "This Ray was not started with ./scripts/ray start, so it cannot restart itself."
        )
    folder = ROOT / ".ray"
    # A copy, because the command changes the files it was started from.
    command = folder / "release-command"
    shutil.copy2(ROOT / "scripts" / "ray-release", command)
    with (folder / "release.log").open("a") as log:
        subprocess.Popen(
            [sys.executable, str(command), *arguments],
            cwd=ROOT,
            env={
                **{k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
                "RAY_CHECKOUT": str(ROOT),
            },
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
