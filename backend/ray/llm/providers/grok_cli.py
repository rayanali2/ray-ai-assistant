"""Grok Build headless adapter."""

import re
from types import MappingProxyType

from ray.llm.base import CompletionRequest, Usage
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
        if request.effort == "quick":
            args += ["--reasoning-effort", "low"]
        if self.model:
            args += ["--model", self.model]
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
