"""Claude Code print-mode stream-json adapter."""

import asyncio
import contextlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import gettempdir
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ray.llm.base import CompletionRequest, LimitWindow, Usage
from ray.llm.prompted_tools import instructions
from ray.llm.providers.cli import CLIProvider, number

_WINDOWS = {"five_hour": "Five-hour session", "seven_day": "Week"}
_USAGE_LINE = re.compile(
    r"^Current (?P<which>session|week \(all models\)): (?P<used>\d+)% used"
    r".*?resets (?P<when>.+?)(?: \((?P<zone>[^)]+)\))?$",
    re.MULTILINE,
)


class ClaudeCLIProvider(CLIProvider):
    name = "claude_cli"
    install_command = "npm install -g @anthropic-ai/claude-code"
    login_command = "claude auth login"

    def __init__(
        self,
        *,
        binary: str = "claude",
        model: str = "",
        quick_model: str = "",
        timeout_seconds: float = 120,
        thorough_timeout: float = 600,
    ) -> None:
        super().__init__(
            binary=binary,
            model=model,
            timeout_seconds=timeout_seconds,
            thorough_timeout=thorough_timeout,
        )
        self.quick_model = quick_model

    def chosen_model(self, request: CompletionRequest) -> str:
        return (self.quick_model if request.effort == "quick" else "") or self.model

    def prepare(self, scratch: Path, request: CompletionRequest) -> list[str]:
        # In a file, because any program can read another's command line, and this can hold
        # excerpts from the person's notes.
        system = request.system or "You are Ray."
        if request.tools:
            system = f"{system}\n\n{instructions(request.tools)}"
        path = scratch / "system.md"
        path.write_text(system)
        return ["--system-prompt-file", str(path)]

    def arguments(self, request: CompletionRequest) -> list[str]:
        tools = ""
        if request.workspace is not None:
            tools = "Read,Grep,Glob" + (",Edit,Write" if request.can_edit else "")
        args = [
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--tools",
            tools,
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--setting-sources",
            "",
            "--settings",
            '{"disableAllHooks":true}',
            "--disable-slash-commands",
            "--no-session-persistence",
        ]
        if request.can_edit:
            args += ["--permission-mode", "acceptEdits"]
        model = self.chosen_model(request)
        if model:
            args += ["--model", model]
        return args

    def prompt(self, request: CompletionRequest) -> str:
        # The system prompt travels on its own; sending it twice would pay for it twice.
        return "\n\n".join(f"{m.role}: {m.content}" for m in request.messages)

    def text(self, event: dict[str, object], emitted: bool) -> str:
        if event.get("type") == "stream_event":
            inner = event.get("event")
            if isinstance(inner, dict) and inner.get("type") == "content_block_delta":
                delta = inner.get("delta")
                if isinstance(delta, dict) and delta.get("type") == "text_delta":
                    value = delta.get("text")
                    return value if isinstance(value, str) else ""
        if event.get("type") == "result" and not emitted:
            result = event.get("result")
            return result if isinstance(result, str) else ""
        return ""

    def usage(self, event: dict[str, object]) -> Usage | None:
        usage = event.get("usage")
        if event.get("type") != "result" or not isinstance(usage, dict):
            return None
        cached = number(usage, "cache_read_input_tokens")
        models = event.get("modelUsage")
        return Usage(
            input_tokens=number(usage, "input_tokens")
            + number(usage, "cache_creation_input_tokens")
            + cached,
            cached_tokens=cached,
            output_tokens=number(usage, "output_tokens"),
            model=next(iter(models), "") if isinstance(models, dict) else "",
        )

    def limits(self, event: dict[str, object]) -> tuple[LimitWindow, ...]:
        info = event.get("rate_limit_info")
        windows = info.get("unifiedWindows") if isinstance(info, dict) else None
        if not isinstance(windows, dict):
            return ()
        found: list[LimitWindow] = []
        for key, label in _WINDOWS.items():
            window = windows.get(key)
            used = window.get("utilization") if isinstance(window, Mapping) else None
            if not isinstance(window, Mapping) or not isinstance(used, int | float):
                continue
            resets = window.get("resetsAt")
            found.append(
                LimitWindow(
                    key=key,
                    label=label,
                    used_percent=round(float(used) * 100, 1),
                    resets_at=datetime.fromtimestamp(resets, UTC)
                    if isinstance(resets, int | float)
                    else None,
                )
            )
        return tuple(found)

    async def read_limits(self) -> list[LimitWindow]:
        """``/usage`` is answered by the CLI itself, so this costs no tokens."""
        binary = await asyncio.to_thread(self.executable)
        if binary is None:
            return []
        # One empty folder for every reading: the CLI keeps a cache for each folder it
        # has ever been started in.
        cwd = Path(gettempdir()) / "ray-limits"
        await asyncio.to_thread(cwd.mkdir, exist_ok=True)
        proc: asyncio.subprocess.Process | None = None
        try:
            async with asyncio.timeout(30):
                proc = await asyncio.create_subprocess_exec(
                    binary,
                    "-p",
                    "/usage",
                    "--output-format",
                    "json",
                    "--no-session-persistence",
                    cwd=cwd,
                    env=self.process_environment(),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                output, _ = await proc.communicate()
            result = json.loads(output)
        except (OSError, ValueError, TimeoutError):
            return []
        finally:
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        text = result.get("result") if isinstance(result, dict) else None
        return parse_usage(text, datetime.now(UTC)) if isinstance(text, str) else []


def parse_usage(text: str, now: datetime) -> list[LimitWindow]:
    windows: list[LimitWindow] = []
    for match in _USAGE_LINE.finditer(text):
        key = "five_hour" if match["which"] == "session" else "seven_day"
        windows.append(
            LimitWindow(
                key=key,
                label=_WINDOWS[key],
                used_percent=float(match["used"]),
                resets_at=_reset_time(match["when"], match["zone"], now),
            )
        )
    return windows


def _reset_time(value: str, zone: str | None, now: datetime) -> datetime | None:
    """``Dec 19 at 6:50am``: no year, and minutes are left out on the hour."""
    try:
        local = now.astimezone(ZoneInfo(zone or "UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        return None
    for pattern in ("%b %d at %I:%M%p", "%b %d at %I%p"):
        try:
            parsed = datetime.strptime(f"{local.year} {value}", f"%Y {pattern}")
        except ValueError:
            continue
        moment = parsed.replace(tzinfo=local.tzinfo)
        # Late December names a day in January.
        if moment < local - timedelta(days=180):
            moment = moment.replace(year=moment.year + 1)
        return moment.astimezone(UTC)
    return None
