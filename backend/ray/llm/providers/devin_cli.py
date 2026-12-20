"""Devin for Terminal print-mode adapter. It answers in plain text."""

import contextlib
import json
from pathlib import Path

from ray.llm.base import CompletionRequest
from ray.llm.providers.cli import CLIProvider

USER_CONFIG = Path("~/.config/devin/config.json")


class DevinCLIProvider(CLIProvider):
    name = "devin_cli"
    login_command = "devin auth login"
    plain_text = True

    def prepare(self, scratch: Path, request: CompletionRequest) -> list[str]:
        """Devin reads other agents' personal instructions and opens files unasked.

        It is here to answer, so it gets the owner's own configuration with both turned off.
        """
        config: dict[str, object] = {}
        with contextlib.suppress(OSError, ValueError):
            loaded = json.loads(USER_CONFIG.expanduser().read_text())
            if isinstance(loaded, dict):
                config = loaded
        config["read_config_from"] = dict.fromkeys(("claude", "cursor", "windsurf"), False)
        config["permissions"] = {"allow": [], "deny": ["Read(**)", "Write(**)", "Exec(*)"]}
        path = scratch / "devin.json"
        path.touch(mode=0o600)
        path.write_text(json.dumps(config))
        return ["--config", str(path)]

    def arguments(self, request: CompletionRequest) -> list[str]:
        args = ["-p", "--respect-workspace-trust", "false", "--permission-mode", "normal"]
        if model := self.chosen_model(request):
            args += ["--model", model]
        return args

    def text(self, event: dict[str, object], emitted: bool) -> str:
        return ""
