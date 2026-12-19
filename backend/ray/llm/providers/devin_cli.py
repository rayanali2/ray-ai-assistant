"""Devin for Terminal print-mode adapter. It answers in plain text."""

from ray.llm.base import CompletionRequest
from ray.llm.providers.cli import CLIProvider


class DevinCLIProvider(CLIProvider):
    name = "devin_cli"
    login_command = "devin auth login"
    plain_text = True

    def arguments(self, request: CompletionRequest) -> list[str]:
        args = ["-p", "--respect-workspace-trust", "false", "--permission-mode", "normal"]
        if self.model:
            args += ["--model", self.model]
        return args

    def text(self, event: dict[str, object], emitted: bool) -> str:
        return ""
