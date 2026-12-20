"""Runs a project's own checks on a worker's changes, inside the sandbox.

The worker does not mark its own work. Ray runs the lint, types and tests that the
project already has, where changed code can reach neither the person's files, nor their
accounts, nor the live database.
"""

import asyncio
import contextlib
import json
import os
import shutil
import signal
import time
import tomllib
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

import structlog

from ray.integrations import sandbox
from ray.leftovers import noted
from ray.services.errors import ServiceError

log = structlog.get_logger()

OUTPUT_CHARS = 6_000
_TOOLS = ("uv", "node", "pnpm", "npm", "git")
_LOCKS = {"pnpm-lock.yaml": "pnpm", "package-lock.json": "npm"}


@dataclass(frozen=True)
class Check:
    folder: str
    command: tuple[str, ...]

    @property
    def name(self) -> str:
        where = f"{self.folder}: " if self.folder not in ("", ".") else ""
        return where + " ".join(self.command)


@dataclass(frozen=True)
class Outcome:
    name: str
    ok: bool
    seconds: float
    output: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class Plan:
    setup: tuple[Check, ...] = ()
    """Fetches dependencies. Run before the worker starts, on code the person wrote."""
    checks: tuple[Check, ...] = ()
    database: str = ""
    """The setting that takes the address of a throwaway Postgres, if one is needed."""


def plan(directory: Path) -> Plan:
    """What the project says about itself, in its root and the folders just below."""
    setup: list[Check] = []
    checks: list[Check] = []
    database = ""
    below = (path for path in sorted(directory.iterdir()) if path.is_dir())
    for folder in (directory, *(path for path in below if not path.name.startswith("."))):
        name = str(folder.relative_to(directory))
        if (folder / "pyproject.toml").is_file() and (folder / "uv.lock").is_file():
            text = (folder / "pyproject.toml").read_text(errors="replace")
            setup.append(Check(name, ("uv", "sync", "--frozen", "--quiet")))
            checks += [Check(name, ("uv", "run", "--no-sync", *c)) for c in _python(folder, text)]
            if "RAY_TEST_DATABASE_URL" in _read(folder / "tests" / "conftest.py"):
                database = "RAY_TEST_DATABASE_URL"
        runner = next((tool for lock, tool in _LOCKS.items() if (folder / lock).is_file()), None)
        if runner and (folder / "package.json").is_file():
            install = ("install", "--frozen-lockfile") if runner == "pnpm" else ("ci",)
            setup.append(Check(name, (runner, *install, "--ignore-scripts")))
            with contextlib.suppress(ValueError, AttributeError):
                scripts = json.loads(_read(folder / "package.json")).get("scripts", {})
                checks += [
                    Check(name, (runner, "run", script))
                    for script in ("lint", "typecheck", "test")
                    if script in scripts
                ]
    return Plan(tuple(setup), tuple(checks), database)


def _python(folder: Path, text: str) -> list[tuple[str, ...]]:
    found: list[tuple[str, ...]] = []
    with contextlib.suppress(tomllib.TOMLDecodeError):
        tools = tomllib.loads(text).get("tool", {})
        if "ruff" in tools:
            found += [("ruff", "check", "."), ("ruff", "format", "--check", ".")]
        if "mypy" in tools:
            packages = [p for p in (folder.name, "src", "ray") if (folder / p).is_dir()]
            found.append(("mypy", *(packages[:1] or ["."])))
        if "importlinter" in tools:
            found.append(("lint-imports",))
    if (folder / "tests").is_dir():
        found.append(("python", "-m", "pytest", "-q"))
    return found


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _path() -> str:
    folders = [str(Path(found).parent) for tool in _TOOLS if (found := shutil.which(tool))]
    return ":".join(dict.fromkeys([*folders, "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))


async def install(directory: Path, wanted: Plan) -> list[Outcome]:
    """Get the dependencies, before anyone has changed anything.

    This has the network, so it must only ever see the person's own committed code.
    Package scripts stay off all the same.
    """
    environment = {
        key: value for key, value in os.environ.items() if key in {"HOME", "LANG", "TMPDIR", "USER"}
    } | {"PATH": _path(), "CI": "1"}
    return [await _run(check, directory, environment, seconds=600) for check in wanted.setup]


async def run(directory: Path, wanted: Plan, home: Path, *, seconds: float = 900) -> list[Outcome]:
    """Every check, in the sandbox. Stops at nothing: all the failures are useful."""
    if not sandbox.available():
        raise ServiceError("This computer cannot isolate the checks, so they were not run.")
    await asyncio.to_thread(home.mkdir, parents=True, exist_ok=True)
    async with _database(bool(wanted.database)) as port:
        extra = {
            "NEXT_TELEMETRY_DISABLED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            # pnpm would fetch the version a project names, or install again when its own
            # differs. There is no network here, and the files are not its to change.
            "pnpm_config_pm_on_fail": "ignore",
            "pnpm_config_verify_deps_before_run": "false",
        }
        if port:
            extra[wanted.database] = f"postgresql+asyncpg://ray:ray@127.0.0.1:{port}/worker_test"
        rules = sandbox.profile(
            write=[directory, home], ports=[port] if port else [], listen=True, home=home
        )
        environment = sandbox.environment(home, path=_path(), extra=extra)
        return [
            await _run(check, directory, environment, seconds=seconds, rules=rules)
            for check in wanted.checks
        ]


async def _run(
    check: Check,
    directory: Path,
    environment: dict[str, str],
    *,
    seconds: float,
    rules: str = "",
) -> Outcome:
    started = time.perf_counter()
    command = sandbox.command(check.command, rules) if rules else list(check.command)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=directory / check.folder,
        env=environment,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    tail = bytearray()

    async def read() -> None:
        assert process.stdout is not None
        while data := await process.stdout.read(65_536):
            tail.extend(data)
            del tail[:-OUTPUT_CHARS]

    ok, note = False, ""
    try:
        with noted(process.pid):
            async with asyncio.timeout(seconds):
                await read()
                ok = await process.wait() == 0
    except TimeoutError:
        note = f"\nStopped after {seconds:.0f} seconds."
    finally:
        # The whole group, whether it ended or not: a test can leave a server behind.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        if process.returncode is None:
            await process.wait()
    seconds = round(time.perf_counter() - started, 1)
    return Outcome(check.name, ok, seconds, tail.decode(errors="replace") + note)


@asynccontextmanager
async def _database(wanted: bool) -> AsyncIterator[int]:
    """A Postgres that exists for these checks only.

    Never the live server under another database name: the test login could reach the
    real one from there.
    """
    if not wanted:
        yield 0
        return
    name = f"ray-check-{uuid.uuid4().hex[:8]}"
    try:
        await _docker(
            "run", "--rm", "--detach", "--name", name, "--publish", "127.0.0.1:0:5432",
            "--tmpfs", "/var/lib/postgresql/data", "--env", "POSTGRES_USER=ray",
            "--env", "POSTGRES_PASSWORD=ray", "--env", "POSTGRES_DB=ray",
            "pgvector/pgvector:pg16",
        )  # fmt: skip
        port = int((await _docker("port", name, "5432/tcp")).split()[0].rpartition(":")[2])
        for _ in range(60):
            # Over TCP: the server that sets itself up first listens on a socket only.
            with contextlib.suppress(ServiceError):
                await _docker("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "ray")
                break
            await asyncio.sleep(0.5)
        else:
            raise ServiceError("The test database did not start.")
        yield port
    finally:
        with contextlib.suppress(ServiceError):
            await asyncio.shield(_docker("rm", "--force", name))


async def _docker(*arguments: str) -> str:
    binary = shutil.which("docker")
    if binary is None:
        raise ServiceError("Docker is needed to test against a throwaway database.")
    process = await asyncio.create_subprocess_exec(
        binary, *arguments, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    output, error = await process.communicate()
    if process.returncode:
        raise ServiceError(f"docker {arguments[0]}: {error.decode(errors='replace')[:200]}")
    return output.decode()


def failures(outcomes: Sequence[Outcome]) -> str:
    """The failed checks, written for whoever has to fix them."""
    return "\n\n".join(
        f"$ {outcome.name}\n{outcome.output[-3_000:]}" for outcome in outcomes if not outcome.ok
    )
