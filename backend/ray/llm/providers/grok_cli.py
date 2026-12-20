"""Grok Build headless adapter."""

import asyncio
import re
import shutil
from datetime import datetime
from types import MappingProxyType

from ray.llm.base import CompletionRequest, LimitWindow, ModelInfo, Usage
from ray.llm.providers.cli import CLIProvider, number


class GrokCLIProvider(CLIProvider):
    name = "grok_cli"
    login_command = "grok login"
    hold_back = 200
    # Grok also reads Claude's and Cursor's personal instructions. They describe the
    # owner's private files, and send it looking for them instead of answering.
    environment = MappingProxyType(
        {
            f"GROK_{vendor}_{kind}_ENABLED": "false"
            for vendor in ("CLAUDE", "CURSOR")
            for kind in ("AGENTS", "HOOKS", "MCPS", "RULES", "SKILLS")
        }
    )

    def arguments(self, request: CompletionRequest) -> list[str]:
        args = [
            "--prompt-file",
            "/dev/stdin",
            "--output-format",
            "streaming-json",
            # Search is the reason to ask Grok. Nothing else is offered, which also keeps
            # the definitions out of every prompt. Opening a page needs a permission that
            # nobody is there to give, and asking for it cancels the whole run.
            "--tools",
            "web_search",
            "--no-subagents",
            "--no-memory",
            "--no-plan",
            "--system-prompt-override",
            "Follow the message. Reply with the finished answer only, never a plan for it.",
            "--max-turns",
            "4" if request.effort == "quick" else "16",
        ]
        reasoning = request.reasoning or ("low" if request.effort == "quick" else "")
        if reasoning:
            args += ["--reasoning-effort", reasoning]
        if model := self.chosen_model(request):
            args += ["--model", model]
        return args

    def text(self, event: dict[str, object], emitted: bool) -> str:
        data = event.get("data")
        if event.get("type") != "text" or not isinstance(data, str):
            return ""
        # Citation markup is drawn by Grok's own interface and means nothing here.
        return re.sub(r"<grok:render.*?</grok:render>", "", data, flags=re.DOTALL)

    def uses_tool(self, event: dict[str, object]) -> bool:
        return event.get("type") == "tool_call"

    def stopped_early(self, event: dict[str, object]) -> bool:
        return event.get("type") == "end" and event.get("stopReason", "end_turn") != "end_turn"

    def usage(self, event: dict[str, object]) -> Usage | None:
        usage = event.get("usage")
        if event.get("type") != "end" or not isinstance(usage, dict):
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

    async def list_models(self) -> list[ModelInfo]:
        binary = await asyncio.to_thread(self.executable)
        text = await self.listing(binary, "models") if binary else ""
        return [
            ModelInfo(id=name, efforts=("low", "medium", "high"), default=bool(default))
            for name, default in re.findall(r"^\s*[*-]\s+(grok-\S+)( \(default\))?", text, re.M)
        ]

    async def read_limits(self) -> list[LimitWindow]:
        """Grok shows its allowance only inside its own terminal. ``quota-axi`` reads it from
        the same signed-in account, without a model call. Without it, the figure is unknown."""
        binary = await asyncio.to_thread(shutil.which, "quota-axi")
        return parse_quota(await self.ask(binary, "--provider", "grok", "--json")) if binary else []


def parse_quota(report: object) -> list[LimitWindow]:
    providers = report.get("providers") if isinstance(report, dict) else None
    windows: list[LimitWindow] = []
    for provider in providers if isinstance(providers, list) else []:
        state = provider.get("state")
        fresh = isinstance(state, dict) and state.get("status") == "fresh"
        if provider.get("provider") != "grok" or not fresh or state.get("stale"):
            continue
        for window in provider.get("windows") or []:
            left = window.get("percentRemaining")
            if window.get("kind") != "weekly" or not isinstance(left, int | float):
                continue
            resets = window.get("resetsAt")
            windows.append(
                LimitWindow(
                    key="weekly",
                    label="Week",
                    used_percent=round(100 - float(left), 1),
                    resets_at=datetime.fromisoformat(resets) if resets else None,
                )
            )
    return windows
