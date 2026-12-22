"""Devin for Terminal print-mode adapter. It answers in plain text."""

import asyncio
import contextlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ray.llm.base import CompletionRequest, LimitWindow
from ray.llm.providers import devin_usage
from ray.llm.providers.cli import CLIProvider

USER_CONFIG = Path("~/.config/devin/config.json")


class DevinCLIProvider(CLIProvider):
    name = "devin_cli"
    login_command = "devin auth login"
    plain_text = True

    def prepare(self, scratch: Path, request: CompletionRequest) -> list[str]:
        return self._configured(scratch)

    async def read_limits(self) -> list[LimitWindow]:
        """The daily and weekly quota, as Devin's own ``/usage`` shows it."""
        binary = await asyncio.to_thread(self.executable)
        if binary is None:
            return []
        with TemporaryDirectory(prefix="ray-devin-") as scratch:
            command = [
                binary, *self._configured(Path(scratch)), "--process-model", "in-process",
                "--respect-workspace-trust", "false", "--permission-mode", "normal",
            ]  # fmt: skip
            if self.model:
                command += ["--model", self.model]
            return await asyncio.to_thread(
                devin_usage.read, command, scratch, self.process_environment()
            )

    def _configured(self, scratch: Path) -> list[str]:
        """Devin reads other agents' personal instructions and opens files unasked.

        It is here to answer, so it gets the owner's own configuration with both turned off.
        """
        config: dict[str, object] = {}
        with contextlib.suppress(OSError, ValueError):
            loaded = json.loads(USER_CONFIG.expanduser().read_text())
            if isinstance(loaded, dict):
                config = loaded
        config["read_config_from"] = dict.fromkeys(("claude", "cursor", "windsurf"), False)
        config["mcpServers"] = {}
        config["permissions"] = {"allow": [], "deny": ["Read(**)", "Write(**)", "Exec(*)"]}
        # With this on, as some owners have it, the list above would count for nothing.
        config["local_tools_bypass_permissions"] = False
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
