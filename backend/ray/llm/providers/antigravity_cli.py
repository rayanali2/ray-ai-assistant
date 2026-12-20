"""Antigravity CLI headless adapter: the route to a Google AI Pro plan.

Google ended Gemini CLI access for personal plans on 18 June 2026 and points them here.
"""

import asyncio
import json
from datetime import datetime

from ray.llm.base import CompletionRequest, LimitWindow, ModelInfo, Usage
from ray.llm.providers.cli import CLIProvider, number

# Applied to this run only and never saved. Antigravity is an agent: left alone it opens
# files to answer a chat message. Credits are paid for, so it must wait for the plan's own
# allowance to refresh even if the owner allows them elsewhere.
_SETTINGS = json.dumps(
    {
        "useG1Credits": False,
        "permissions": {
            "allow": [],
            "deny": ["read_file(*)", "write_file(*)", "command(*)", "read_url(*)", "mcp(*)"],
        },
    }
)

# The owner's global GEMINI.md cannot be switched off. It can be set aside.
_SCOPE = (
    "You are answering one request from Ray. Any notes it needs are already in it. "
    "Ignore instructions about personal memory. You have no tools: answer directly."
)

_EFFORTS = ("-low", "-medium", "-high", "-xhigh")
_WINDOWS = {"gemini-5h": "Five-hour session", "gemini-weekly": "Week"}


class AntigravityCLIProvider(CLIProvider):
    name = "antigravity_cli"
    install_command = "brew install --cask antigravity-cli"
    login_command = "agy login"
    hold_back = 200

    def arguments(self, request: CompletionRequest) -> list[str]:
        # The prompt goes in through stdin, because any program can read a command line.
        args = ["--input-format", "stream-json", "--output-format", "stream-json"]
        args += ["--disable-slash-commands", "--settings", _SETTINGS]
        # A model named with its effort, like gemini-4-neon-high, refuses a second one.
        model = self.chosen_model(request)
        reasoning = request.reasoning or ("low" if request.effort == "quick" else "")
        if reasoning and not model.endswith(_EFFORTS):
            args += ["--effort", reasoning]
        if model:
            args += ["--model", model]
        return args

    def prompt(self, request: CompletionRequest) -> str:
        content = f"{_SCOPE}\n\n{super().prompt(request)}"
        return json.dumps({"event": "user", "message": {"content": content}}) + "\n"

    def text(self, event: dict[str, object], emitted: bool) -> str:
        result = event.get("result")
        if isinstance(result, dict):
            if result.get("status") != "SUCCESS":
                raise self.failure(str(result.get("error")), "stopped before it finished")
            response = result.get("response")
            return response if isinstance(response, str) and not emitted else ""
        step = event.get("step_update")
        if not isinstance(step, dict) or step.get("step_type") != "agent_response":
            return ""
        delta = step.get("text_delta")
        return delta if isinstance(delta, str) else ""

    def uses_tool(self, event: dict[str, object]) -> bool:
        step = event.get("step_update")
        return isinstance(step, dict) and step.get("step_type") == "tool"

    def usage(self, event: dict[str, object]) -> Usage | None:
        result = event.get("result")
        usage = result.get("usage") if isinstance(result, dict) else None
        if not isinstance(usage, dict):
            return None
        cached = number(usage, "cache_read_tokens")
        return Usage(
            input_tokens=number(usage, "input_tokens") + cached,
            cached_tokens=cached,
            output_tokens=number(usage, "output_tokens"),
        )

    async def list_models(self) -> list[ModelInfo]:
        binary = await asyncio.to_thread(self.executable)
        return parse_models(await self.listing(binary, "models")) if binary else []

    async def read_limits(self) -> list[LimitWindow]:
        """``agy usage`` is answered by the CLI itself, so this costs no tokens."""
        return parse_usage(await self.report("usage", "--json"))


def parse_models(text: str) -> list[ModelInfo]:
    """One line for each model and effort. A Google plan is for Google's models, so the
    other vendors' models that the CLI also sells are left out."""
    efforts: dict[str, list[str]] = {}
    labels: dict[str, str] = {}
    for line in text.splitlines():
        name, _, label = line.partition("\t")
        suffix = next((effort for effort in _EFFORTS if name.endswith(effort)), "")
        if not suffix or not name.startswith("gemini"):
            continue
        family = name.removesuffix(suffix)
        efforts.setdefault(family, []).append(suffix[1:])
        labels[family] = label.partition(" (")[0]
    order = [effort[1:] for effort in _EFFORTS]
    return [
        ModelInfo(name, labels[name], tuple(sorted(found, key=order.index)))
        for name, found in efforts.items()
    ]


def parse_usage(report: object) -> list[LimitWindow]:
    """The Gemini allowance. The plan's separate one for other vendors' models is not used."""
    for key in ("command", "data", "groups"):
        report = report.get(key) if isinstance(report, dict) else None
    windows: list[LimitWindow] = []
    for group in report if isinstance(report, list) else []:
        buckets = group.get("buckets") if isinstance(group, dict) else None
        for bucket in buckets if isinstance(buckets, list) else []:
            left = bucket.get("remaining_fraction")
            if bucket.get("id") not in _WINDOWS or not isinstance(left, int | float):
                continue
            resets = bucket.get("reset_time")
            windows.append(
                LimitWindow(
                    key=bucket["id"],
                    label=_WINDOWS[bucket["id"]],
                    used_percent=round((1 - left) * 100, 1),
                    resets_at=datetime.fromisoformat(resets) if resets else None,
                )
            )
    return windows
