"""Gives a coding provider a separate checkout to work in.

It never gets the person's own working copy. A git worktree contains only committed
files, so ignored secrets such as ``.env`` are not in it, and whatever the provider
changes stays on its own branch until the person merges it.
"""

import asyncio
import re
import shutil
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from ray.config import Settings, get_settings
from ray.services.errors import ServiceError


def projects(settings: Settings | None = None) -> dict[str, Path]:
    """The git repositories inside the configured folders, by folder name."""
    found: dict[str, Path] = {}
    for root in (settings or get_settings()).project_roots:
        base = Path(root).expanduser()
        if not base.is_dir():
            continue
        for path in (base, *sorted(base.iterdir())):
            if (path / ".git").is_dir():
                found.setdefault(path.name, path.resolve())
    return found


def find(name: str) -> Path:
    available = projects()
    if not available:
        raise ServiceError("No project folders are set. Add them to RAY_PROJECT_ROOTS in .env.")
    wanted = _key(name)
    exact = [path for key, path in available.items() if _key(key) == wanted]
    close = [path for key, path in available.items() if wanted and wanted in _key(key)]
    if exact or len(close) == 1:
        return (exact or close)[0]
    raise ServiceError(f"No single project matches {name!r}. Available: {', '.join(available)}.")


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


async def _git(directory: Path, *arguments: str) -> str:
    process = await asyncio.create_subprocess_exec(
        "git",
        "-C",
        str(directory),
        *arguments,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    output, error = await process.communicate()
    if process.returncode:
        raise ServiceError(f"git {arguments[0]} failed: {error.decode(errors='replace')[:200]}")
    return output.decode(errors="replace")


@asynccontextmanager
async def reading(repository: Path) -> AsyncIterator[Path]:
    """A throwaway checkout of the latest commit."""
    directory = _directory(repository)
    await _git(repository, "worktree", "add", "--detach", str(directory), "HEAD")
    try:
        yield directory
    finally:
        await _discard(repository, directory)


@asynccontextmanager
async def changing(repository: Path) -> AsyncIterator[tuple[Path, str]]:
    """A checkout on a new branch. Kept if anything in it changed or was committed."""
    directory = _directory(repository)
    branch = f"ray/{directory.name.rsplit('-', 1)[-1]}"
    start = await _head(repository)
    await _git(repository, "worktree", "add", "-b", branch, str(directory), start)
    try:
        yield directory, branch
    finally:
        touched = await _git(directory, "status", "--porcelain")
        # Providers are told not to commit. One that does anyway must not lose its work.
        commits = await _git(directory, "log", "--oneline", f"{start}..HEAD")
        if not touched.strip() and not commits.strip():
            await _discard(repository, directory)
            await _git(repository, "branch", "-D", branch)


async def changes(directory: Path, repository: Path) -> str:
    """A summary of what was changed since the branch began, new files included."""
    await _git(directory, "add", "--all", "--intent-to-add")
    base = (await _git(directory, "merge-base", "HEAD", await _head(repository))).strip()
    return (await _git(directory, "diff", "--stat", base)).strip()


async def _head(repository: Path) -> str:
    return (await _git(repository, "rev-parse", "HEAD")).strip()


def _directory(repository: Path) -> Path:
    parent = get_settings().data_dir / "worktrees"
    parent.mkdir(parents=True, exist_ok=True)
    return parent / f"{repository.name}-{uuid.uuid4().hex[:8]}"


async def _discard(repository: Path, directory: Path) -> None:
    await _git(repository, "worktree", "remove", "--force", str(directory))
    await asyncio.to_thread(shutil.rmtree, directory, ignore_errors=True)
