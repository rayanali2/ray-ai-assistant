"""Antigravity CLI print-mode adapter: the route to a Google AI Pro plan.

Google ended Gemini CLI access for personal plans on 18 June 2026 and points them
here. Written from the published command reference; it has not yet answered a real
request on this project, and Ray shows it as not connected until it does.
"""

from ray.llm.base import CompletionRequest, Usage
from ray.llm.providers.cli import CLIProvider, number


class AntigravityCLIProvider(CLIProvider):
    name = "antigravity_cli"
    install_command = "brew install --cask antigravity-cli"
    login_command = "agy login"

    def arguments(self, request: CompletionRequest) -> list[str]:
        # Plan mode reads and answers; it does not change files or run commands.
        args = ["--output-format", "json", "--mode", "plan", "-p", self.prompt(request)]
        if self.model:
            args += ["--model", self.model]
        return args

    def text(self, event: dict[str, object], emitted: bool) -> str:
        response = event.get("response")
        return response if isinstance(response, str) and not emitted else ""

    def usage(self, event: dict[str, object]) -> Usage | None:
        usage = event.get("usage")
        if not isinstance(usage, dict):
            return None
        return Usage(
            input_tokens=number(usage, "input_tokens"),
            cached_tokens=number(usage, "cached_tokens"),
            output_tokens=number(usage, "output_tokens"),
            model=self.model,
        )
