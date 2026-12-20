"""Runs one approved task through SleepyToken, held in by macOS.

Ray decides when; SleepyToken drives the agent, saves its work and writes the report.
Upstream relies on prompts and command filters to keep an agent in bounds. Here the
boundary is the sandbox: the agent works in a separate clone, sees nothing of the home
folder, can start only the programs listed for it, and reaches only its own vendor.

Its work comes back as one commit, rebuilt by a git that the agent never configured.
"""

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import signal
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import structlog

from ray.config import get_settings
from ray.integrations import sandbox
from ray.services.errors import ServiceError

log = structlog.get_logger()

VERSION = "1.1.0"
COMMIT = "8fe956732b9b8fd4f01bb099120e27cd9925b2bd"
NOTES = ("TASK.md", "SPEC.md", "GRILL.md", "NOTES.md", "DONE.md", "DONE.previous.md")
"""SleepyToken's own files in the task folder. They are never part of the result."""

_BUILTIN_AGENTS = (
    "claude", "codex", "gemini", "agy", "grok", "cursor", "copilot", "opencode", "qwen",
    "droid", "amp", "goose", "crush", "aider",
)  # fmt: skip
_AGENT = "ray"
_LARGEST_DIFF = 20_000_000
_SECONDS_TO_SAVE = 6
"""After being told to stop, before everything still running is killed."""
_ELSEWHERE = ("/private/tmp", "/private/var/folders", "/Volumes", "/Users/Shared")
_CHECK_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"


# -- who may work unattended --------------------------------------------------


@dataclass(frozen=True)
class Agent:
    """How a coding CLI is run unattended, and everything it may touch."""

    provider: str
    command: tuple[str, ...]
    """``{prompt}`` is replaced by SleepyToken's fixed instructions, never the task."""
    hosts: frozenset[str]
    programs: tuple[str, ...] = ()
    """What may be started, besides SleepyToken and git. Nothing else can be."""
    keychain: bool = False
    """It signs in with its own entry in the login keychain, which it may only read."""
    environment: Mapping[str, str] = field(default_factory=dict)


CANNOT: dict[str, str] = {
    "codex_cli": (
        "Codex works through a shell, and macOS does not let its own sandbox run inside "
        "Ray's. In Ray's alone, that shell could read Codex's sign-in file."
    ),
}


def agent_for(provider: str, *, model: str = "", effort: str = "") -> Agent:
    """The enforced way to run this account unattended, or a refusal that says why."""
    if provider != "claude_cli":
        raise ServiceError(
            CANNOT.get(provider, "Ray has no enforced way to run this account unattended.")
        )
    binary = _native(get_settings().claude_cli_binary)
    command = [
        binary, "-p", "{prompt}",
        "--output-format", "stream-json", "--verbose",
        "--tools", "Read,Grep,Glob,Edit,Write",
        "--permission-mode", "acceptEdits",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--setting-sources", "",
        "--settings", json.dumps(
            # The program needs the keychain file to sign in. The model's file tools do not.
            {"disableAllHooks": True, "permissions": {"deny": [
                f"{tool}({place}/**)"
                for tool in ("Read", "Edit")
                for place in (f"/{Path.home()}/Library", "~/Library")
            ]}}
        ),
        "--disable-slash-commands", "--no-session-persistence",
    ]  # fmt: skip
    if model:
        command += ["--model", model]
    if effort:
        command += ["--effort", effort]
    return Agent(
        provider=provider,
        command=tuple(command),
        # Not the sign-in host. Renewing a sign-in replaces it, and the keychain is read
        # only here, so a renewal could sign the person out. It fails harmlessly instead.
        hosts=frozenset({"api.anthropic.com"}),
        programs=(binary, "/usr/bin/security"),
        keychain=True,
        environment={
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
        },
    )


def _native(name: str) -> str:
    """The real file behind a CLI's name. A script would need an interpreter, and an
    interpreter can do anything."""
    found = shutil.which(name)
    if found is None:
        raise ServiceError(f"{name} is not installed.")
    path = Path(found).resolve()
    with path.open("rb") as file:
        if file.read(2) == b"#!":
            raise ServiceError(f"{name} is a script here. Install its native version first.")
    return str(path)


def program() -> Path:
    """The SleepyToken that was built and tested from the pinned source, unchanged since."""
    settings = get_settings()
    chosen = settings.sleepytoken_binary
    path = (
        Path(chosen).expanduser()
        if chosen
        else settings.data_dir / "tools" / f"sleepytoken-{COMMIT[:7]}" / "sleepytoken"
    )
    record = path.with_name("SHA256")
    if not path.is_file() or not record.is_file():
        raise ServiceError("SleepyToken is not installed. Run scripts/build-sleepytoken first.")
    wanted = settings.sleepytoken_sha256 or record.read_text().split()[0]
    if hashlib.sha256(path.read_bytes()).hexdigest() != wanted:
        raise ServiceError("SleepyToken has changed since it was built, so it was not run.")
    return path.resolve()


# -- the run's own folder --------------------------------------------------------


@dataclass(frozen=True)
class Folder:
    """Everything one run touches. Only the named parts are writable from inside it."""

    root: Path

    @property
    def checkout(self) -> Path:
        return self.root / "checkout"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def state(self) -> Path:
        return self.root / "state"

    @property
    def out(self) -> Path:
        return self.root / "out"

    @property
    def temp(self) -> Path:
        return self.root / "temp"

    @property
    def writable(self) -> tuple[Path, ...]:
        return (self.checkout, self.home, self.state, self.out, self.temp)

    @property
    def log(self) -> Path:
        return self.root / "run.log"

    @property
    def _base(self) -> Path:
        return self.root / "base"

    @property
    def base(self) -> str:
        """The commit the work started from."""
        return self._base.read_text().strip()

    async def prepare(self, repository: Path, *, title: str, request: str, spec: str) -> None:
        """Make the checkout, or keep the one an earlier run left, and write the task."""
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        for path in (self.home, self.state, self.temp):
            # Made anew each time. A link an agent left in one would lead Ray, which is not
            # in a sandbox, to wherever it points.
            if path.exists():
                await asyncio.to_thread(shutil.rmtree, path)
            path.mkdir(mode=0o700)
        self.out.mkdir(exist_ok=True, mode=0o700)
        if not self.checkout.is_dir():
            await self._clone(repository)
        # Left by a git that was killed. Nothing else is using this folder by now.
        (self.checkout / ".git" / "index.lock").unlink(missing_ok=True)
        done = self.checkout / "DONE.md"
        if done.is_file():
            # An earlier run's word that it finished says nothing about this one.
            done.replace(self.checkout / "DONE.previous.md")
        heading = " ".join(title.split())
        _private(
            self.checkout / "TASK.md",
            f"# {heading}\n\nKind: fix\n\n## What should exist by morning\n\n{request}\n",
        )
        _private(self.checkout / "SPEC.md", spec)

    async def _clone(self, repository: Path) -> None:
        """A shallow copy of the latest commit: no remote, no hooks, no uncommitted files."""
        part = self.root / "checkout.part"
        await asyncio.to_thread(shutil.rmtree, part, ignore_errors=True)
        await _git(
            self.root, "clone", "--quiet", "--depth", "1", "--no-tags", "--single-branch",
            "--template=", f"file://{repository}", str(part),
        )  # fmt: skip
        taken = (await _git(part, "ls-files", "--", *NOTES)).split()
        if taken:
            raise ServiceError(
                f"This project has its own {', '.join(taken)}, which SleepyToken would "
                "mistake for its notes."
            )
        await _git(part, "remote", "remove", "origin")
        await _git(part, "checkout", "--quiet", "-B", "night")
        for setting in ("gc.auto=0", "maintenance.auto=false"):
            await _git(part, "config", *setting.split("="))
        (part / ".git" / "info").mkdir(exist_ok=True)
        (part / ".git" / "info" / "exclude").write_text("\n".join([*NOTES, ".sleepytoken/", ""]))
        self._base.write_text(await _git(part, "rev-parse", "HEAD"))
        part.rename(self.checkout)

    def finished(self) -> bool:
        return bool(self.read(self.checkout / "DONE.md").strip())

    async def tidy(self) -> None:
        """Once the work is on its branch, keep only the checkout, the log and the report."""
        for name in ("home", "state", "temp", "checks", "checks-home", "result.git"):
            await asyncio.to_thread(shutil.rmtree, self.root / name, ignore_errors=True)

    def events(self) -> list[dict[str, str]]:
        """What SleepyToken logged in its latest run here."""
        events = _lines(self.read(self._latest("events.jsonl")))
        return [{key: str(value) for key, value in event.items()} for event in events]

    def last_result(self) -> dict[str, object]:
        """What the agent's own log says of how its latest run ended, if it says so in JSON."""
        logs = sorted((self.checkout / ".sleepytoken").glob("*.log"))
        results = [
            line
            for line in _lines(self.read(logs[-1] if logs else None))
            if line.get("type") == "result"
        ]
        return results[-1] if results else {}

    def read(self, path: Path | None) -> str:
        """A file the agent could have written. A link out of this folder is not followed."""
        if path is None:
            return ""
        real = path.resolve()
        if not real.is_relative_to(self.root.resolve()) or not real.is_file():
            return ""
        return real.read_text(errors="replace")

    def report(self) -> Path | None:
        return self._latest("REPORT.md")

    def _latest(self, name: str) -> Path | None:
        inside = self.root.resolve()
        found = [p for p in self.out.glob(f"*/{name}") if p.resolve().is_relative_to(inside)]
        return max(found, key=lambda path: path.stat().st_mtime, default=None)


def _lines(text: str) -> list[dict[str, object]]:
    found = []
    for line in text.splitlines():
        with contextlib.suppress(ValueError):
            value = json.loads(line)
            if isinstance(value, dict):
                found.append(value)
    return found


def _private(path: Path, text: str) -> None:
    """Write a file only this user can read. Replaced, so a link left there is not followed."""
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(text)


# -- what is allowed ---------------------------------------------------------------


def _git_folder() -> Path:
    """Where git's own programs are. ``/usr/bin/git`` on a Mac only looks this up."""
    found = shutil.which("git")
    if found == "/usr/bin/git" and Path("/usr/bin/xcrun").exists():
        asked = subprocess.run(
            ["/usr/bin/xcrun", "-f", "git"], capture_output=True, text=True, timeout=30
        )
        found = asked.stdout.strip() or None
    if found is None:
        raise ServiceError("git is not installed.")
    return Path(found).resolve().parent


def rules(folder: Folder, agent: Agent, *, sleepytoken: Path, ports: Sequence[int]) -> str:
    """The seatbelt profile for a run: SleepyToken, git and the agent, all alike."""
    git = _git_folder()
    started = [str(sleepytoken), str(git / "git"), "/usr/bin/caffeinate", *agent.programs]
    keychain = Path.home() / "Library/Keychains/login.keychain-db"
    base = sandbox.profile(
        write=folder.writable,
        read=[sleepytoken, *(Path(p) for p in agent.programs), *([keychain] * agent.keychain)],
        private=[Path.home(), *(Path(p) for p in _ELSEWHERE)],
        ports=ports,
        run=agent.programs,
    )
    own_git = folder.checkout.resolve() / ".git"
    # A git setting can name a program to run, so the agent must not be able to write one.
    fixed = [own_git, own_git / "config", own_git / "config.worktree", own_git / "commondir"]
    # Nor may it put something else where Ray expects one of these folders.
    fixed += [path.resolve() for path in folder.writable]
    return "\n".join(
        [
            base,
            f"(deny file-write* {_each('literal', fixed)})",
            f"(deny file-write* {_each('subpath', [own_git / 'hooks', own_git / 'info'])})",
            "(deny process-exec*)",
            f"(allow process-exec* {_each('literal', started)}"
            f" {_each('subpath', [git.parent / 'libexec/git-core'])})",
        ]
    )


def _each(kind: str, paths: Iterable[str | Path]) -> str:
    return " ".join(f"({kind} {json.dumps(str(path), ensure_ascii=False)})" for path in paths)


def _environment(folder: Folder, agent: Agent, proxy: Mapping[str, str]) -> dict[str, str]:
    return sandbox.environment(
        folder.home,
        path=f"{_git_folder()}:/usr/bin:/bin",
        extra={
            "TMPDIR": str(folder.temp),
            "CLAUDE_CODE_TMPDIR": str(folder.temp),
            "USER": os.environ.get("USER", ""),
            "SLEEPYTOKEN_HOME": str(folder.state),
            "SLEEPYTOKEN_NO_NOTIFY": "1",
            "NO_COLOR": "1",
            **agent.environment,
            **proxy,
        },
    )


def _configuration(folder: Folder, agent: Agent) -> str:
    """Nothing to mine, nobody to notify, and one agent."""

    def text(value: object) -> str:
        return json.dumps(value, ensure_ascii=False)

    return "\n".join(
        [
            "max_tasks = 1",
            "first_pick = 1",
            # Longer than any run: an account at its limit is left alone, not asked again.
            "retry_minutes = 1440",
            "[sources]",
            "only = []",
            f"repos = [{text(str(folder.state / 'none'))}]",
            f"[agents.{_AGENT}]",
            f"command = {text(list(agent.command))}",
            *(f"[agents.{name}]\nenabled = false" for name in _BUILTIN_AGENTS),
            "",
        ]
    )


# -- running -----------------------------------------------------------------------------


class Tree:
    """A program and everything it starts, including what tries to detach itself."""

    def __init__(self, record: Path, home: Path) -> None:
        self.record = record
        self.home = home
        self.known: dict[int, str] = {}
        """Process id to start time, because ids are used again."""

    @classmethod
    def left_by(cls, record: Path, home: Path) -> "Tree":
        """What an earlier Ray was running here when it died."""
        tree = cls(record, home)
        with contextlib.suppress(OSError, ValueError, AttributeError):
            tree.known = {int(k): str(v) for k, v in json.loads(record.read_text()).items()}
        return tree

    async def look(self) -> set[int]:
        """Find new members, and say which are still running."""
        table = await _output("/bin/ps", "-axo", "pid=,ppid=,pgid=,stat=,lstart=")
        marked = await _output("/bin/ps", "-axEww", "-o", "pid=,command=")
        rows: dict[int, tuple[int, int, str]] = {}
        for line in table.splitlines():
            pid, parent, group, state, started = line.split(None, 4)
            if not state.startswith("Z"):
                rows[int(pid)] = int(parent), int(group), started.strip()
        alive = {pid for pid, started in self.known.items() if rows.get(pid, _GONE)[2] == started}
        ours = f" HOME={self.home} "
        alive |= {int(line.split(None, 1)[0]) for line in marked.splitlines() if ours in line + " "}
        alive &= rows.keys()
        while True:
            groups = {rows[pid][1] for pid in alive} & alive
            more = {p for p, (up, group, _) in rows.items() if up in alive or group in groups}
            if more <= alive:
                break
            alive |= more
        alive.discard(os.getpid())
        before = len(self.known)
        self.known |= {pid: rows[pid][2] for pid in alive}
        if len(self.known) != before:
            await asyncio.to_thread(self.record.write_text, json.dumps(self.known))
        return alive

    async def kill(self) -> None:
        """End all of it. Asked again until nothing is left, as it may still be starting things."""
        for _ in range(50):
            alive = await self.look()
            if not alive:
                self.record.unlink(missing_ok=True)
                return
            for pid in alive:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGKILL)
            await asyncio.sleep(0.1)
        raise ServiceError("Something from the unattended run could not be stopped.")


_GONE = (0, 0, "")


class Run:
    """SleepyToken at work on one task."""

    def __init__(self, folder: Folder, process: asyncio.subprocess.Process, tree: Tree) -> None:
        self.folder = folder
        self._process = process
        self._tree = tree

    async def wait(self, seconds: float) -> bool:
        """Whether it ended by itself within this time."""
        await self._tree.look()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(self._process.wait()), seconds)
        return self._process.returncode is not None

    async def stop(self) -> None:
        """Ask it to save and end, then end whatever is left. Safe to call again."""
        if self._process.returncode is None:
            await self._tree.look()
            with contextlib.suppress(ProcessLookupError):
                self._process.terminate()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._process.wait()), _SECONDS_TO_SAVE)
        await self._tree.kill()
        await self._process.wait()


def _tree(folder: Folder) -> Tree:
    return Tree.left_by(folder.root / "processes.json", folder.home)


async def clear(folder: Folder) -> None:
    """End anything a lost run left behind, so two never work in one folder."""
    if folder.root.is_dir():
        await _tree(folder).kill()


async def start(folder: Folder, agent: Agent, *, minutes: int, egress: Mapping[str, str]) -> Run:
    """Give the prepared task to SleepyToken, for at most this many minutes.

    The sandbox opens only the port in ``egress``, the environment of a proxy.
    """
    sleepytoken = await asyncio.to_thread(program)
    _private(folder.state / "config.toml", _configuration(folder, agent))
    if agent.keychain:
        link = folder.home / "Library" / "Keychains" / "login.keychain-db"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(Path.home() / "Library/Keychains/login.keychain-db")
    ports = [int(egress["HTTPS_PROXY"].rpartition(":")[2])] if egress else []
    profile = await asyncio.to_thread(rules, folder, agent, sleepytoken=sleepytoken, ports=ports)
    command = sandbox.command(
        [
            # The task itself is in the folder: a command line can be read by any program.
            str(sleepytoken), "--config", str(folder.state / "config.toml"),
            "run", f"continue {folder.checkout}",
            # A duration, because a clock time has no date and can occur twice in a night.
            "--for", f"{minutes}m", "--run-minutes", str(minutes),
            "--max-tasks", "1", "--agents", _AGENT, "--out", str(folder.out),
        ],
        profile,
    )  # fmt: skip
    descriptor = os.open(folder.log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=folder.state,
            env=await asyncio.to_thread(_environment, folder, agent, egress),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=descriptor,
            stderr=descriptor,
            start_new_session=True,
        )
    finally:
        os.close(descriptor)
    tree = _tree(folder)
    tree.known = {process.pid: await _started(process.pid)}
    return Run(folder, process, tree)


async def _started(pid: int) -> str:
    return (await _output("/bin/ps", "-o", "lstart=", "-p", str(pid))).strip()


# -- bringing the work back ------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """The work as one commit on top of where it started, outside the agent's reach."""

    commit: str
    stat: str
    files: tuple[str, ...]
    added: str
    """Every added line and file name, for a secret scan."""


async def checkpoint(folder: Folder) -> None:
    """Save what is there, from inside the sandbox: the agent may have prepared this git."""
    if not (folder.checkout / ".git").is_dir():
        return
    (folder.checkout / ".git" / "index.lock").unlink(missing_ok=True)
    who = ["-c", "user.name=Ray", "-c", "user.email=ray@localhost", "-c", "commit.gpgsign=false"]
    await _inside(folder, "add", "--all")
    if await _inside(folder, "status", "--porcelain"):
        await _inside(folder, *who, "commit", "--quiet", "--no-verify", "-m", "Ray: checkpoint")


async def collect(folder: Folder, repository: Path, message: str) -> Change | None:
    """The finished work, rebuilt as a single commit. None if nothing changed."""
    if (await _inside(folder, "rev-list", "--count", f"{folder.base}..HEAD")).strip() == "0":
        return None
    bundle = folder.out / "result.bundle"
    bundle.unlink(missing_ok=True)
    await _inside(folder, "bundle", "create", "--quiet", str(bundle), "HEAD", f"^{folder.base}")

    # From here on git runs outside the sandbox, so it must not see the agent's settings.
    store = folder.root / "result.git"
    await asyncio.to_thread(shutil.rmtree, store, ignore_errors=True)
    await _git(folder.root, "init", "--quiet", "--bare", "--template=", str(store))
    shared = (await _git(repository, "rev-parse", "--git-common-dir")).strip()
    objects = (repository / shared / "objects").resolve()
    (store / "objects" / "info").mkdir(exist_ok=True)
    (store / "objects" / "info" / "alternates").write_text(f"{objects}\n")
    await _git(
        store, "-c", "fetch.fsckObjects=true", "fetch", "--quiet", "--no-tags",
        str(bundle), "HEAD:refs/heads/raw",
    )  # fmt: skip
    if not (await _git(store, "diff", "--name-only", folder.base, "raw")).strip():
        return None
    commit = (
        await _git(
            store, "-c", "user.name=Ray", "-c", "user.email=ray@localhost",
            "commit-tree", "raw^{tree}", "-p", folder.base, "-m", message,
        )
    ).strip()  # fmt: skip
    await _git(store, "update-ref", "refs/heads/result", commit)

    plain = ("--no-ext-diff", "--no-textconv", "--no-color", folder.base, commit)
    files = [f for f in (await _git(store, "diff", "--name-only", "-z", *plain)).split("\0") if f]
    diff = await _git(store, "diff", "--text", *plain, limit=_LARGEST_DIFF)
    added = [line[1:] for line in diff.splitlines() if line.startswith("+")]
    return Change(
        commit=commit,
        stat=(await _git(store, "diff", "--stat", *plain)).strip(),
        files=tuple(files),
        added="\n".join([*files, *added]),
    )


async def publish(folder: Folder, repository: Path, change: Change, branch: str) -> str:
    """Add the commit to the person's repository as a new branch. Nothing is checked out."""
    taken = (await _git(repository, "branch", "--list", "--format=%(refname:short)")).split()
    name, number = branch, 2
    while name in taken:
        name, number = f"{branch}-{number}", number + 1
    await _git(
        repository, "-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "--quiet",
        "--no-tags", "--no-write-fetch-head", str(folder.root / "result.git"),
        f"refs/heads/result:refs/heads/{name}",
    )  # fmt: skip
    return name


async def check(folder: Folder, commands: Sequence[str], *, seconds: float) -> list[dict[str, str]]:
    """Run the agreed checks on exactly the commit that came back, with no network.

    They run code the agent wrote, so they get a fresh copy and no sign-in of any kind.
    """
    if not commands:
        return []
    place, home = folder.root / "checks", folder.root / "checks-home"
    for path in (place, home):
        await asyncio.to_thread(shutil.rmtree, path, ignore_errors=True)
    home.mkdir(mode=0o700)
    await _git(
        folder.root, "clone", "--quiet", "--depth", "1", "--branch", "result", "--template=",
        f"file://{folder.root / 'result.git'}", str(place),
    )  # fmt: skip
    profile = sandbox.profile(
        write=[place, home], private=[Path.home(), *(Path(p) for p in _ELSEWHERE)]
    )
    results = []
    for command in commands:
        code, output = await _bounded(
            sandbox.command(["/bin/sh", "-c", command], profile),
            place,
            sandbox.environment(home, path=_CHECK_PATH),
            Tree(folder.root / "checks.json", home),
            seconds,
        )
        outcome = "passed" if code == 0 else "timed out" if code is None else "failed"
        results.append({"command": command, "outcome": outcome, "output": output[-2000:]})
    return results


async def _bounded(
    command: Sequence[str], cwd: Path, env: dict[str, str], tree: Tree, seconds: float
) -> tuple[int | None, str]:
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    tree.known = {process.pid: await _started(process.pid)}
    assert process.stdout is not None
    tail = bytearray()

    async def read(stream: asyncio.StreamReader) -> None:
        while data := await stream.read(65_536):
            tail.extend(data)
            del tail[:-16_000]

    reading = asyncio.create_task(read(process.stdout))
    code: int | None = None
    try:
        async with asyncio.timeout(seconds):
            while process.returncode is None:
                await tree.look()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(process.wait()), 1)
            code = process.returncode
    except TimeoutError:
        pass
    finally:
        await tree.kill()
        await process.wait()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(reading, 5)
    return code, tail.decode(errors="replace")


async def _inside(folder: Folder, *arguments: str) -> str:
    """Git on the agent's checkout, inside the sandbox and with nothing else to start."""
    git = _git_folder() / "git"
    nobody = Agent(provider="", command=(), hosts=frozenset())
    profile = await asyncio.to_thread(rules, folder, nobody, sleepytoken=git, ports=())
    return await _output(
        *sandbox.command([str(git), *_SAFE, *arguments], profile),
        cwd=folder.checkout,
        env=sandbox.environment(folder.home, path=f"{git.parent}:/usr/bin:/bin"),
    )


_SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")


async def _git(directory: Path, *arguments: str, limit: int = 0) -> str:
    """Git on a repository the agent could not have changed, without the person's settings."""
    return await _output(
        "/usr/bin/git",
        "-C",
        str(directory),
        *_SAFE,
        *arguments,
        env=sandbox.environment(directory, path="/usr/bin:/bin"),
        limit=limit,
    )


async def _output(
    *command: str, cwd: Path | None = None, env: Mapping[str, str] | None = None, limit: int = 0
) -> str:
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, error = await process.communicate()
    finally:
        if process.returncode is None:
            # Cancelled. Left alone, it would wait for ever for someone to read its output.
            process.kill()
    if process.returncode and not command[0].endswith("/ps"):
        detail = error.decode(errors="replace").strip()[:200]
        raise ServiceError(f"{Path(command[0]).name} failed: {detail}")
    if limit and len(output) > limit:
        raise ServiceError("The change is too large to check for secrets, so it stays put.")
    return output.decode(errors="replace")
