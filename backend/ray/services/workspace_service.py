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
from dataclasses import dataclass, replace
from pathlib import Path

from ray.config import Settings, get_settings
from ray.integrations import itself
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
    if _key(name) in ("ray", "rayitself"):
        return itself.repository()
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
        # A worker can write files in its checkout. None of them may become a command
        # that git runs for Ray, outside the worker's sandbox.
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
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


async def git_output(directory: Path, *arguments: str) -> str:
    """What a read-only git command prints, for callers outside this module."""
    return await _git(directory, *arguments)


@asynccontextmanager
async def reading(repository: Path) -> AsyncIterator[Path]:
    """A throwaway checkout of the latest commit."""
    directory = _directory(repository)
    await _git(repository, "worktree", "add", "--detach", str(directory), "HEAD")
    try:
        yield directory
    finally:
        await _discard(repository, directory)


@dataclass(frozen=True)
class Checkout:
    """A lasting separate copy that a job works in."""

    repository: Path
    directory: Path
    branch: str
    base: str


async def open_checkout(
    repository: Path, *, directory: str = "", branch: str = "", base: str = ""
) -> Checkout:
    """A new copy on a new branch, or the one an earlier attempt left."""
    if directory and branch and Path(directory).is_dir():  # noqa: ASYNC240
        checkout = Checkout(repository, Path(directory), branch, base or await _head(repository))
        await _confirm(checkout)
        return checkout
    if directory and branch:
        # The folder is gone, but not the work that was committed in it.
        try:
            await _git(repository, "rev-parse", "--verify", f"refs/heads/{branch}")
        except ServiceError as exc:
            raise ServiceError(f"Its files and its branch {branch} are both gone.") from exc
        await _git(repository, "worktree", "add", "--force", directory, branch)
        return Checkout(repository, Path(directory), branch, base or await _head(repository))
    path = _directory(repository)
    name = f"ray/{path.name.rsplit('-', 1)[-1]}"
    start = base or await _head(repository)
    await _git(repository, "worktree", "add", "-b", name, str(path), start)
    return Checkout(repository, path, name, start)


async def build_on(checkout: Checkout, commits: list[str]) -> Checkout:
    """Bring in finished work this job depends on, so that its own diff is only its own."""
    identity = ("-c", "user.name=Ray", "-c", "user.email=ray@localhost")
    try:
        for commit in commits:
            await _git(
                checkout.directory, *identity, "merge", "--quiet", "--no-edit", "--no-gpg-sign",
                commit,
            )  # fmt: skip
    except ServiceError as exc:
        await _git(checkout.directory, "merge", "--abort")
        raise ServiceError(
            "The earlier pieces of work change the same lines. Merge them first, then resume."
        ) from exc
    return replace(checkout, base=await _head(checkout.directory))


def _linked(checkout: Checkout) -> bool:
    link = checkout.directory / ".git"
    target = link.read_text().strip() if link.is_file() and not link.is_symlink() else ""
    # The repository's own record of the copy, which is out of the worker's reach. Git
    # chooses its name, which is not always the folder's.
    for record in (checkout.repository / ".git" / "worktrees").glob("*/gitdir"):
        if Path(record.read_text().strip()).resolve() == link.resolve():
            return target.removeprefix("gitdir: ") == str(record.parent)
    return False


async def _confirm(checkout: Checkout) -> None:
    """The copy still points at its own repository and is on its own branch.

    Git reads its settings from wherever this one line leads, and settings can name
    programs to run. A worker that changed it must not choose them.
    """
    if not await asyncio.to_thread(_linked, checkout):
        raise ServiceError("The copy's git link was changed, so its work was not read.")
    present = (await _git(checkout.directory, "branch", "--show-current")).strip()
    if present != checkout.branch:
        raise ServiceError(
            f"The copy was moved to {present or 'no branch'}, so its work was not read. "
            f"It belongs on {checkout.branch}."
        )


async def diff(checkout: Checkout, *options: str) -> str:
    """Everything that changed since the branch began, new files included."""
    await _confirm(checkout)
    await _git(checkout.directory, "add", "--all", "--intent-to-add")
    return await _git(
        checkout.directory, "diff", "--no-ext-diff", "--no-textconv", *options, checkout.base
    )


async def commit(checkout: Checkout, message: str) -> str:
    """Record the work on its own branch. Empty when there is nothing to record."""
    await _confirm(checkout)
    await _git(checkout.directory, "add", "--all")
    if (await _git(checkout.directory, "status", "--porcelain")).strip():
        identity = ("-c", "user.name=Ray", "-c", "user.email=ray@localhost")
        await _git(
            checkout.directory, *identity, "commit", "--no-gpg-sign", "--quiet", "-m", message
        )
    head = await _head(checkout.directory)
    return "" if head == checkout.base else head


async def discard(checkout: Checkout) -> None:
    """Remove a copy that holds no work."""
    await _discard(checkout.repository, checkout.directory)
    await _git(checkout.repository, "branch", "-D", checkout.branch)


async def _head(repository: Path) -> str:
    return (await _git(repository, "rev-parse", "HEAD")).strip()


def _directory(repository: Path) -> Path:
    parent = get_settings().data_dir / "worktrees"
    parent.mkdir(parents=True, exist_ok=True)
    return parent / f"{repository.name}-{uuid.uuid4().hex[:8]}"


async def _discard(repository: Path, directory: Path) -> None:
    await _git(repository, "worktree", "remove", "--force", str(directory))
    await asyncio.to_thread(shutil.rmtree, directory, ignore_errors=True)


def own_secrets() -> list[str]:
    """Values of Ray's own that must never appear in work, a log excerpt or a commit."""
    settings = get_settings()
    password = re.search(r"://[^:/@]+:([^@]+)@", settings.database_url)
    return [
        value
        for value in (
            settings.api_token,
            settings.gemini_api_key,
            settings.notion_token,
            settings.google_client_secret,
            password[1] if password else "",
        )
        if value
    ]
