"""Hands engineering work to the FirstMate that is already installed.

FirstMate owns its queue, worktrees, workers and reviews. This only uses the commands it
documents for outside callers: its inbox to submit and to read replies, its read-only
fleet snapshot to see progress, and its control plane to interrupt or stop a worker.
"""

import asyncio
import contextlib
import json
import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from ray.config import claude_profile_folders, get_settings
from ray.integrations.outside import scrub
from ray.services.errors import ServiceError

_SAVED_UNANNOUNCED = 3


@dataclass(frozen=True)
class Ready:
    installed: bool
    receiving: bool
    """A FirstMate session is running and reads its inbox."""
    detail: str


Session = Literal["closed", "busy", "idle", "typing", "trust", "asking", "unclear"]
"""What the FirstMate session that Ray opened is doing, read from its own screen.

closed: there is none. busy: in a turn. idle: at an empty prompt. typing: someone has unsent
words there. trust: it asks whether a folder is trusted. asking: it asks something else."""


@dataclass(frozen=True)
class FleetTask:
    id: str
    state: str
    """working, parked, done, blocked, paused, failed or unknown, as FirstMate says it."""
    detail: str
    harness: str
    branch: str
    pull_request: str
    needs_decision: bool
    about: str = ""
    """What it was told to do."""
    window: str = ""
    """Its own terminal, where what it is really doing can be read."""


@dataclass(frozen=True)
class Progress:
    acknowledged: bool
    reply: str
    tasks: tuple[FleetTask, ...]
    outcomes: tuple[tuple[str, str], ...] = ()
    """What each finished worker reported: (task id, words)."""


_NOT_DONE = re.compile(
    r"\b(?:fail(?:ed|s|ure)?|cancel\w*|abandon\w*|gave up|gives up|crash\w*|aborted|blocked"
    r"|stopped (?:early|before)|(?:could not|couldn't|unable to) (?:finish|complete|continue))\b",
    re.I,
)


class FirstMate:
    def __init__(self, code: Path | None = None, home: Path | None = None) -> None:
        settings = get_settings()
        folder = code or (
            Path(settings.firstmate_dir).expanduser() if settings.firstmate_dir else None
        )
        self.code = folder
        self.home = home or (
            Path(settings.firstmate_home).expanduser() if settings.firstmate_home else folder
        )

    @property
    def installed(self) -> bool:
        return self.code is not None and (self.code / "bin" / "fm-inbox.sh").is_file()

    async def _run(
        self, script: str, *arguments: str, text: str | None = None, seconds: float = 60
    ) -> tuple[int, str, str]:
        if not self.installed or self.code is None:
            raise ServiceError("FirstMate is not set up. Set RAY_FIRSTMATE_DIR to its folder.")
        environment = {k: v for k, v in os.environ.items() if not k.startswith("RAY_")}
        environment["FM_HOME"] = str(self.home)
        process = await asyncio.create_subprocess_exec(
            str(self.code / "bin" / script),
            *arguments,
            cwd=self.code,
            env=environment,
            stdin=asyncio.subprocess.PIPE if text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(seconds):
                output, error = await process.communicate(text.encode() if text else None)
        except TimeoutError as exc:
            raise ServiceError("FirstMate did not answer.") from exc
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        return (
            process.returncode or 0,
            output.decode(errors="replace"),
            error.decode(errors="replace").strip()[:300],
        )

    async def _json(self, script: str, *arguments: str, schema: str) -> dict[str, object]:
        code, output, error = await self._run(script, *arguments)
        with contextlib.suppress(ValueError):
            report = json.loads(output)
            if isinstance(report, dict) and report.get("schema") == schema:
                return report
        raise ServiceError(error or f"FirstMate's answer was not understood (exit {code}).")

    async def ready(self) -> Ready:
        if not self.installed:
            return Ready(False, False, "FirstMate is not set up.")
        report = await self._json("fm-inbox.sh", "ready", schema="fm-primary-ready.v1")
        if report.get("can_receive") is True:
            return Ready(True, True, "FirstMate is running.")
        lock = report.get("lock")
        held = isinstance(lock, dict) and lock.get("state") == "held"
        return Ready(
            True,
            False,
            "FirstMate is open, but is not watching its inbox."
            if held
            else "FirstMate is not running.",
        )

    async def submit(self, request_id: str, body: str) -> str:
        """Save the request in FirstMate's inbox. The same id never makes a second note."""
        code, output, error = await self._run(
            "fm-inbox.sh", "note", "--request-id", request_id, "--json", "-", text=body
        )
        if code not in (0, _SAVED_UNANNOUNCED):
            raise ServiceError(f"FirstMate did not take the request: {error}")
        with contextlib.suppress(ValueError, AttributeError):
            note = str(json.loads(output).get("id") or "")
            if note:
                return note
        raise ServiceError("FirstMate saved the request but did not say under which id.")

    async def progress(self, note: str, prefix: str) -> Progress:
        receipts, fleet = await asyncio.gather(
            self._json(
                "fm-inbox.sh",
                "receipts",
                "--all-pending",
                "--all-handled",
                "--all-replies",
                schema="fm-inbox-receipts.v1",
            ),
            self._json("fm-fleet-snapshot.sh", "--json", schema="fm-fleet-snapshot.v1"),
        )
        outcomes = await asyncio.to_thread(self._outcomes, prefix)
        reports = await asyncio.to_thread(self._reports, _rows(fleet, "scout_reports"), prefix)
        handled = [n for n in _rows(receipts, "handled") if n.get("id") == note]
        replies = [str(r.get("body", "")) for r in _rows(receipts, "replies") if r["id"] == note]
        tasks = [
            _task(row) for row in _rows(fleet, "tasks") if str(row.get("id")).startswith(prefix)
        ]
        tasks = list(await asyncio.gather(*(self._seen(task) for task in tasks)))
        # A worker that has ended leaves the fleet. How it ended is in the outcome record, in words.
        tasks = [
            replace(t, detail=outcomes[t.id]) if t.state == "done" and t.id in outcomes else t
            for t in tasks
        ]
        known = {t.id for t in tasks}
        tasks += [
            FleetTask(name, self._how(said, name in reports), said, "", "", "", False)
            for name, said in outcomes.items()
            if name not in known
        ]
        return Progress(
            acknowledged=bool(handled),
            reply=replies[-1] if replies else "",
            tasks=tuple(tasks),
            outcomes=tuple(sorted((outcomes | reports).items())),
        )

    @staticmethod
    def _how(said: str, reported: bool) -> str:
        """A row in the record means only that something happened. A report means it was done."""
        return "failed" if not reported and _NOT_DONE.search(said) else "done"

    async def _seen(self, task: FleetTask) -> FleetTask:
        """A worker, corrected by its own screen.

        FirstMate calls one busy from the moment it opens its window. One that sits at a
        question there is not working, and only a person can answer it.
        """
        about = await asyncio.to_thread(self._told, task.id)
        task = replace(task, about=about)
        tmux = shutil.which("tmux")
        # Of Codex, FirstMate itself often cannot tell, and says unknown.
        readable = task.state in ("working", "unknown") and task.harness in ("claude", "codex")
        if not readable or not task.window or tmux is None:
            return task
        shown = await _tmux(tmux, "capture-pane", "-p", "-e", "-t", f"={task.window}")
        if shown is None:
            return replace(task, detail="its window could not be read")
        at = read_screen(shown)
        if at in ("trust", "asking"):
            asks = (
                "asks whether it may use a folder" if at == "trust" else "has a question on screen"
            )
            window = task.window.rpartition(":")[2]
            return replace(
                task,
                state="needs_you",
                detail=f"{asks}. Answer it in the window {window} of: tmux attach -t {SESSION}",
            )
        if at == "busy":
            return replace(task, state="working", detail=last_step(shown) or "thinking")
        if "\u203a" in shown or at in ("idle", "typing"):
            # At its prompt with the task still open: it gave up, asks something, or has only
            # answered on its screen. FirstMate has to look, and nobody works meanwhile.
            said = last_step(shown)
            return replace(
                task, state="stopped", detail=f"stopped. It says: {said}" if said else ""
            )
        return task if task.state == "unknown" else replace(task, detail="starting up")

    def _told(self, name: str) -> str:
        """The first sentences of the brief FirstMate wrote for a worker."""
        if self.home is None or not re.fullmatch(r"[\w.-]+", name):
            return ""
        with contextlib.suppress(OSError):
            brief = (self.home / "data" / name / "brief.md").read_text(errors="replace")
            _, _, rest = brief.partition("## Captain's intent")
            return scrub(" ".join(rest.partition("\n## ")[0].split()), 260)
        return ""

    def _reports(self, rows: list[dict[str, object]], prefix: str) -> dict[str, str]:
        """The full reports of workers that only looked, where they wrote one."""
        found: dict[str, str] = {}
        for row in rows:
            name, path = str(row.get("id") or ""), Path(str(row.get("path") or ""))
            # Only from FirstMate's own folder, whatever its snapshot says.
            if not name.startswith(prefix) or self.home is None:
                continue
            with contextlib.suppress(OSError, ValueError):
                path.resolve().relative_to(self.home.resolve())
                if text := path.read_text(errors="replace").strip():
                    found[name] = scrub(text, MAX_REPORT)
        return found

    def _outcomes(self, prefix: str) -> dict[str, str]:
        """What each finished worker of this job reported, from FirstMate's own record."""
        if self.home is None:
            return {}
        found: dict[str, str] = {}
        with contextlib.suppress(OSError):
            for line in (self.home / "state" / "branch-outcomes.jsonl").read_text().splitlines():
                with contextlib.suppress(ValueError, AttributeError):
                    row = json.loads(line)
                    name, said = str(row.get("task") or ""), str(row.get("summary") or "")
                    if name.startswith(prefix) and said:
                        found[name] = scrub(said, MAX_OUTCOME)
        return found

    async def session(self) -> Session:
        """What the session Ray opened is doing now."""
        tmux = shutil.which("tmux")
        if tmux is None:
            return "closed"
        shown = await _tmux(tmux, "capture-pane", "-p", "-e", "-t", f"={SESSION}:")
        return "closed" if shown is None else read_screen(shown)

    async def wake(self, note: str, about: str = "") -> bool:
        """Say a line in Ray's own FirstMate session, if it is waiting at its prompt.

        FirstMate watches its inbox only from inside its own turns, so an idle session needs a
        turn. Only the session Ray started is ever written to, and only when it is idle.
        """
        tmux = shutil.which("tmux")
        if tmux is None or await self.session() != "idle":
            return False
        line = (
            about
            or f"Ray saved a note in your inbox (id {note}). Read your inbox and go on with it."
        )
        if await _tmux(tmux, "send-keys", "-t", f"={SESSION}:", "-l", line) is None:
            return False
        # Sent and taken are two things: only a session that then begins a turn was woken.
        for _ in range(WAKE_LOOKS):
            await _tmux(tmux, "send-keys", "-t", f"={SESSION}:", "Enter")
            await asyncio.sleep(WAKE_WAIT)
            if await self.session() == "busy":
                return True
        return False

    async def workers(self) -> list[dict[str, str]]:
        """Everyone FirstMate has, with what each is doing, whoever asked for it."""
        fleet = await self._json("fm-fleet-snapshot.sh", "--json", schema="fm-fleet-snapshot.v1")
        seen = await asyncio.gather(*(self._seen(_task(row)) for row in _rows(fleet, "tasks")))
        return [
            {
                "name": task.id, "by": task.harness, "state": task.state, "doing": task.detail,
                "told_to": task.about,
            }
            for task in seen
        ]  # fmt: skip

    async def unfinished(self) -> list[str]:
        """What FirstMate already has in hand, whoever asked for it."""
        fleet = await self._json("fm-fleet-snapshot.sh", "--json", schema="fm-fleet-snapshot.v1")
        tasks = [_task(row) for row in _rows(fleet, "tasks")]
        return [task.id for task in tasks if task.state != "done"]

    async def control(self, task: str, verb: str) -> bool:
        """``interrupt`` or ``exit``. Both keep the worktree and everything in it."""
        code, _, _ = await self._run("fm-control.sh", task, verb, seconds=90)
        return code == 0

    def _claude(self, model: str, effort: str) -> list[str]:
        """Claude Code as this FirstMate opens it for its own workers: its home says with which
        permissions. Bypassing them is never chosen from here."""
        chosen = ""
        if self.home is not None:
            with contextlib.suppress(OSError):
                chosen = (self.home / "config" / "claude-permission-mode").read_text().strip()
        return [
            "claude",
            *(["--permission-mode", "auto"] if chosen == "auto" else []),
            *(["--model", model] if model else []),
            *(["--effort", effort] if effort else []),
            _OPENING,
        ]

    async def start(self, *, model: str = "", effort: str = "", provider: str = "") -> None:
        """Open FirstMate the way its own instructions do: an agent in its folder.

        In tmux, so that it outlives Ray and the person can attach to it. ``provider`` says
        which Claude sign-in it uses.
        """
        account = str(claude_profile_folders(get_settings().claude_profiles).get(provider) or "")
        tmux = shutil.which("tmux")
        if tmux is None or not self.installed or self.code is None:
            raise ServiceError("FirstMate needs tmux and its folder to be started from here.")
        if (await self.ready()).receiving:
            return
        process = await asyncio.create_subprocess_exec(
            tmux, "new-session", "-d", "-s", SESSION, "-c", str(self.code),
            "-e", f"FM_HOME={self.home}",
            *(["-e", f"CLAUDE_CONFIG_DIR={account}"] if account else []),
            *self._claude(model, effort),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env={k: v for k, v in os.environ.items() if not k.startswith("RAY_")},
        )  # fmt: skip
        _, error = await process.communicate()
        if process.returncode:
            raise ServiceError(f"tmux: {error.decode(errors='replace').strip()[:200]}")


SESSION = "ray-firstmate"
MAX_OUTCOME = 1500
MAX_REPORT = 5000
WAKE_LOOKS = 3
WAKE_WAIT = 2.0

_STYLE = re.compile(r"\x1b\[([0-9;:]*)m")
_ESCAPE = re.compile(r"\x1b(?:\[[0-9;?:]*[A-Za-z]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[()][A-Z0-9])")


def read_screen(screen: str) -> Session:
    """What Claude Code is doing, from what it shows. ``screen`` keeps its colours, because
    a suggestion in the prompt is only told from typed words by being faint."""
    plain = _ESCAPE.sub("", screen)
    # Only what is at the bottom counts. A question further up has been answered.
    plain = "\n".join([line for line in plain.splitlines() if line.strip()][-24:])
    if re.search(
        r"do you trust|trust (?:this|the files in this) folder|created or\s+one\s+you\s+trust",
        plain,
        re.IGNORECASE,
    ):
        return "trust"
    if re.search(r"^\s*\u276f\s*1\.\s|\benter to confirm\b", plain, re.MULTILINE | re.IGNORECASE):
        return "asking"
    if "esc to interrupt" in plain:
        return "busy"
    prompts = [line for line in screen.splitlines() if "\u276f" in _ESCAPE.sub("", line)]
    if not prompts:
        return "unclear"
    after = prompts[-1].partition("\u276f")[2]
    return "typing" if _typed(after) else "idle"


def last_step(screen: str) -> str:
    """The latest thing Claude Code or Codex says it is doing, in its own words."""
    lines = [line.strip() for line in _ESCAPE.sub("", screen).splitlines()]
    steps = [
        # Codex names what it does in one line, and to what in the next.
        line[1:].strip() + (f": {after[1:].strip()}" if after.startswith("\u2514") else "")
        for line, after in zip(lines, [*lines[1:], ""], strict=True)
        if line[:1] in ("\u23fa", "\u2022") and "esc to interrupt" not in line
    ]
    return scrub(" ".join(steps[-1].split()), 140) if steps else ""


def _typed(styled: str) -> bool:
    """Whether anything but a faint suggestion stands there."""
    faint = False
    position = 0
    for mark in _STYLE.finditer(styled):
        if not faint and _ESCAPE.sub("", styled[position : mark.start()]).strip("\xa0 "):
            return True
        codes = mark[1].split(";") if mark[1] else ["0"]
        if "0" in codes or "22" in codes:
            faint = False
        if "2" in codes and not {"38", "48"} & set(codes):
            faint = True
        position = mark.end()
    return not faint and bool(_ESCAPE.sub("", styled[position:]).strip("\xa0 "))


async def _tmux(tmux: str, *arguments: str) -> str | None:
    process = await asyncio.create_subprocess_exec(
        tmux, *arguments, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    output, _ = await process.communicate()
    return output.decode(errors="replace") if process.returncode == 0 else None


_OPENING = (
    "Ray opened this session. Start it the usual way, then read your inbox and go on with "
    "what is there."
)


def _rows(report: dict[str, object], key: str) -> list[dict[str, object]]:
    rows = report.get(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _task(row: dict[str, object]) -> FleetTask:
    def inside(key: str) -> dict[str, object]:
        value = row.get(key)
        return value if isinstance(value, dict) else {}

    current, hints = inside("current_state"), inside("hints")
    return FleetTask(
        id=str(row.get("id")),
        state=str(current.get("state") or "unknown"),
        detail=str(current.get("detail") or hints.get("last_event_text") or "")[:300],
        harness=str(row.get("harness") or ""),
        branch=str(row.get("branch") or ""),
        pull_request=str(inside("pr").get("url") or ""),
        needs_decision=bool(hints.get("pending_decision")),
        window=str(inside("endpoint").get("target") or ""),
    )
