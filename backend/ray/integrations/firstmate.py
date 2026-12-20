"""Hands engineering work to the FirstMate that is already installed.

FirstMate owns its queue, worktrees, workers and reviews. This only uses the commands it
documents for outside callers: its inbox to submit and to read replies, its read-only
fleet snapshot to see progress, and its control plane to interrupt or stop a worker.
"""

import asyncio
import contextlib
import json
import os
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from ray.config import get_settings
from ray.integrations.outside import scrub
from ray.services.errors import ServiceError

_SAVED_UNANNOUNCED = 3


@dataclass(frozen=True)
class Ready:
    installed: bool
    receiving: bool
    """A FirstMate session is running and reads its inbox."""
    detail: str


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


@dataclass(frozen=True)
class Progress:
    acknowledged: bool
    reply: str
    tasks: tuple[FleetTask, ...]
    outcomes: tuple[tuple[str, str], ...] = ()
    """What each finished worker reported: (task id, words)."""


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
        handled = [n for n in _rows(receipts, "handled") if n.get("id") == note]
        replies = [str(r.get("body", "")) for r in _rows(receipts, "replies") if r["id"] == note]
        tasks = [
            _task(row) for row in _rows(fleet, "tasks") if str(row.get("id")).startswith(prefix)
        ]
        # A worker that has finished leaves the fleet. What it found is in the outcome record.
        tasks = [
            replace(t, detail=outcomes[t.id]) if t.state == "done" and t.id in outcomes else t
            for t in tasks
        ]
        known = {t.id for t in tasks}
        tasks += [
            FleetTask(name, "done", said, "", "", "", False)
            for name, said in outcomes.items()
            if name not in known
        ]
        return Progress(
            acknowledged=bool(handled),
            reply=replies[-1] if replies else "",
            tasks=tuple(tasks),
            outcomes=tuple(sorted(outcomes.items())),
        )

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

    async def session_open(self) -> bool:
        """Whether the session Ray starts is there, idle or not."""
        tmux = shutil.which("tmux")
        return tmux is not None and await _tmux(tmux, "has-session", "-t", SESSION) is not None

    async def wake(self, note: str) -> bool:
        """Say a line in Ray's own FirstMate session, if it is waiting at its prompt.

        FirstMate watches its inbox only from inside its own turns, so an idle session needs a
        turn. Only the session Ray started is ever written to, and only when it is idle.
        """
        tmux = shutil.which("tmux")
        if tmux is None:
            return False
        shown = await _tmux(tmux, "capture-pane", "-p", "-t", SESSION)
        if shown is None or "esc to interrupt" in shown or "\u276f" not in shown:
            return False
        line = f"Ray saved a note in your inbox (id {note}). Read your inbox and go on with it."
        return (
            await _tmux(tmux, "send-keys", "-t", SESSION, "-l", line) is not None
            and await _tmux(tmux, "send-keys", "-t", SESSION, "Enter") is not None
        )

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

    async def start(self, *, model: str = "", effort: str = "", account: str = "") -> None:
        """Open FirstMate the way its own instructions do: an agent in its folder.

        In tmux, so that it outlives Ray and the person can attach to it. ``account`` is the
        folder of another Claude sign-in.
        """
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
    )
