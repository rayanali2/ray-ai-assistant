"""Codex exec JSONL adapter; only completed agent messages are user-visible."""

import asyncio
import contextlib
import json
from datetime import UTC, datetime

from ray.llm.base import CompletionRequest, LimitWindow, ModelInfo, Usage
from ray.llm.providers.cli import CLIProvider, number

# Codex is a coding agent, and left alone it answers a chat message by exploring the
# disk. In conversation it gets no shell, browser, or connected apps. Given a project,
# it gets its shell back, because that is how it reads files.
_NEVER = (
    "apps",
    "plugins",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "multi_agent",
    "image_generation",
    "hooks",
    "goals",
    "skill_search",
)
_SHELL = ("shell_tool", "unified_exec")


# The owner's global AGENTS.md cannot be switched off. It can be set aside.
_SCOPE = (
    "You are answering one request from Ray. Any notes it needs are already in it. "
    "Ignore instructions about personal memory, and open nothing outside this folder. "
    "The tools Ray describes in the request are the only ones that act for the user. Your own "
    "built-in tools, including update_plan, do nothing for them: never use or mention them, "
    "and never say a tool is unavailable when Ray lists it."
)


class CodexCLIProvider(CLIProvider):
    name = "codex_cli"
    install_command = "npm install -g @openai/codex"
    login_command = "codex login"
    last_message_only = True

    def __init__(
        self,
        *,
        binary: str = "codex",
        model: str = "",
        timeout_seconds: float = 120,
        thorough_timeout: float = 600,
    ) -> None:
        super().__init__(
            binary=binary,
            model=model,
            timeout_seconds=timeout_seconds,
            thorough_timeout=thorough_timeout,
        )

    def arguments(self, request: CompletionRequest) -> list[str]:
        args = [
            "exec",
            "--json",
            "--sandbox",
            "workspace-write" if request.can_edit else "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
        ]
        for feature in _NEVER if request.workspace else _NEVER + _SHELL:
            args += ["--disable", feature]
        if request.workspace is None:
            # Instruction files written for coding sessions have no place in a chat.
            args += ["-c", "project_doc_max_bytes=0"]
        args += ["-c", f"developer_instructions={json.dumps(_SCOPE)}"]
        reasoning = request.reasoning or ("low" if request.effort == "quick" else "")
        if reasoning:
            args += ["-c", f"model_reasoning_effort={json.dumps(reasoning)}"]
        args.append("-")
        if model := self.chosen_model(request):
            args += ["--model", model]
        return args

    def text(self, event: dict[str, object], emitted: bool) -> str:
        if event.get("type") == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                return text if isinstance(text, str) else ""
        return ""

    def usage(self, event: dict[str, object]) -> Usage | None:
        usage = event.get("usage")
        if event.get("type") != "turn.completed" or not isinstance(usage, dict):
            return None
        return Usage(
            input_tokens=number(usage, "input_tokens"),
            cached_tokens=number(usage, "cached_input_tokens"),
            output_tokens=number(usage, "output_tokens"),
        )

    async def read_limits(self) -> list[LimitWindow]:
        """Codex's own app server reports the allowance without a model call."""
        return parse_rate_limits(await self._app_server("account/rateLimits/read"))

    async def list_models(self) -> list[ModelInfo]:
        return parse_models(await self._app_server("model/list", {}))

    async def _app_server(self, method: str, params: dict[str, object] | None = None) -> object:
        binary = await asyncio.to_thread(self.executable)
        if binary is None:
            return None
        proc: asyncio.subprocess.Process | None = None
        try:
            async with asyncio.timeout(30):
                proc = await asyncio.create_subprocess_exec(
                    binary,
                    "app-server",
                    env=self.process_environment(),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    limit=4 * 1024 * 1024,
                )
                assert proc.stdin is not None and proc.stdout is not None
                messages: tuple[dict[str, object], ...] = (
                    {
                        "id": 1,
                        "method": "initialize",
                        "params": {"clientInfo": {"name": "ray", "version": "1"}},
                    },
                    {"method": "initialized"},
                    {"id": 2, "method": method} | ({} if params is None else {"params": params}),
                )
                for message in messages:
                    proc.stdin.write(json.dumps(message).encode() + b"\n")
                await proc.stdin.drain()
                async for line in proc.stdout:
                    reply = json.loads(line)
                    if isinstance(reply, dict) and reply.get("id") == 2:
                        result: object = reply.get("result")
                        return result
        except (OSError, ValueError, TimeoutError):
            return None
        finally:
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        return None


def parse_models(result: object) -> list[ModelInfo]:
    listed = result.get("data") if isinstance(result, dict) else None
    models: list[ModelInfo] = []
    for item in listed if isinstance(listed, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        efforts = item.get("supportedReasoningEfforts")
        models.append(
            ModelInfo(
                id=item["id"],
                label=str(item.get("displayName") or item["id"]),
                efforts=tuple(
                    str(effort["reasoningEffort"])
                    for effort in (efforts if isinstance(efforts, list) else [])
                    if isinstance(effort, dict) and effort.get("reasoningEffort")
                ),
                default=bool(item.get("isDefault")),
            )
        )
    return models


def parse_rate_limits(result: object) -> list[LimitWindow]:
    limits = result.get("rateLimits") if isinstance(result, dict) else None
    windows: list[LimitWindow] = []
    for slot in ("primary", "secondary"):
        window = limits.get(slot) if isinstance(limits, dict) else None
        used = window.get("usedPercent") if isinstance(window, dict) else None
        if not isinstance(window, dict) or not isinstance(used, int | float):
            continue
        minutes = number(window, "windowDurationMins")
        resets = window.get("resetsAt")
        windows.append(
            LimitWindow(
                key=slot,
                label=_window_label(minutes),
                used_percent=float(used),
                resets_at=datetime.fromtimestamp(resets, UTC)
                if isinstance(resets, int | float)
                else None,
            )
        )
    return windows


def _window_label(minutes: int) -> str:
    if minutes == 300:
        return "Five-hour session"
    if minutes == 10_080:
        return "Week"
    if minutes and minutes % 1_440 == 0:
        return f"{minutes // 1_440} days"
    return f"{minutes // 60} hours" if minutes >= 60 else "Current window"
