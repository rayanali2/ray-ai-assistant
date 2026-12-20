"""Uses Codevisor through the interface it documents: its MCP server, over stdio.

Codevisor keeps its own sessions, terminals and settings. Ray can see its agents, start
one in a project the person has open there, and stop it. Nothing here reads its database.
"""

import asyncio
import contextlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from ray.services.errors import ServiceError

_APPS = (Path("/Applications/Codevisor.app"), Path("~/Applications/Codevisor.app").expanduser())
# Its own names for the agents that Ray knows by their provider.
HARNESSES = {
    "claude_cli": "claude-code",
    "codex_cli": "codex",
    "antigravity_cli": "antigravity",
    "gemini": "gemini",
    "grok_cli": "grok-build",
    "devin_cli": "devin",
}
_INSIDE = "Contents/Resources/server/darwin-arm64/bin/codevisor"


@dataclass(frozen=True)
class Status:
    installed: bool
    running: bool
    detail: str


def binary() -> str | None:
    found = shutil.which("codevisor")
    if found:
        return found
    return next((str(app / _INSIDE) for app in _APPS if (app / _INSIDE).is_file()), None)


class Codevisor:
    def __init__(self, command: str | None = None, port: int | None = None) -> None:
        self.command = command or binary()
        self.port = port

    def _environment(self) -> dict[str, str]:
        return {k: v for k, v in os.environ.items() if not k.startswith("RAY_")}

    async def status(self) -> Status:
        if self.command is None:
            return Status(
                False, False, "Codevisor is not installed. Move it from its disk image to "
                "Applications so that its command stays available.",
            )  # fmt: skip
        process = await asyncio.create_subprocess_exec(
            self.command,
            "status",
            "--json",
            env=self._environment(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        output, _ = await process.communicate()
        running = False
        with contextlib.suppress(ValueError, AttributeError):
            running = bool(json.loads(output).get("running"))
        return Status(
            True, running, "Codevisor is running." if running else "Codevisor is not running."
        )

    async def agents(self) -> list[dict[str, object]]:
        result = await self.execute("List the agents", "return (await agents.list({})).items")
        return [row for row in result if isinstance(row, dict)] if isinstance(result, list) else []

    async def start_agent(
        self, *, title: str, prompt: str, project: str, harness: str = "", label: str = ""
    ) -> str:
        """Start an agent in a worktree of its own. Returns the id to follow it by."""
        wanted: dict[str, object] = {
            "title": title,
            "prompt": prompt,
            "project": project,
            "checkout": "worktree",
            "standalone": True,
            "labels": {"ray": label},
        }
        if harness:
            wanted["harness"] = harness
        # One request, one agent: after a crash the label finds the one that was started.
        code = (
            "const wanted = " + json.dumps(wanted) + ";"
            "const known = await agents.list({ label: 'ray=' + wanted.labels.ray });"
            "const mine = known.items.find((a) => a.labels && a.labels.ray === wanted.labels.ray);"
            "const agent = mine ?? (await agents.start(wanted));"
            "return { agentId: agent.agentId }"
        )
        result = await self.execute("Start an agent for Ray", code)
        agent = result.get("agentId") if isinstance(result, dict) else None
        if not isinstance(agent, str):
            raise ServiceError("Codevisor did not say which agent it started.")
        return agent

    async def agent_status(self, agent: str) -> dict[str, object]:
        result = await self.execute(
            "Check an agent", f"return await agents.status({{ agentId: {json.dumps(agent)} }})"
        )
        return result if isinstance(result, dict) else {}

    async def cancel(self, agent: str) -> None:
        await self.execute(
            "Stop an agent", f"return await agents.cancel({{ agentId: {json.dumps(agent)} }})"
        )

    async def execute(self, description: str, code: str, *, seconds: float = 90) -> object:
        """One call to Codevisor's ``execute`` tool. ``code`` is Ray's own; anything that
        comes from a person is put into it as JSON."""
        if self.command is None:
            raise ServiceError("Codevisor is not installed.")
        arguments = ["mcp"] + (["--port", str(self.port)] if self.port else [])
        process = await asyncio.create_subprocess_exec(
            self.command,
            *arguments,
            env=self._environment(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=8 * 1024 * 1024,
        )
        try:
            async with asyncio.timeout(seconds):
                client = {"name": "ray", "version": "1"}
                await _call(
                    process,
                    1,
                    "initialize",
                    {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": client},
                )
                _write(process, {"method": "notifications/initialized"})
                result = await _call(
                    process,
                    2,
                    "tools/call",
                    {
                        "name": "execute",
                        "arguments": {
                            "description": description,
                            "code": f"async () => {{ {code} }}",
                        },
                    },
                )
        except (TimeoutError, OSError) as exc:
            raise ServiceError("Codevisor did not answer. Is it open?") from exc
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        return _content(result)


def _write(process: asyncio.subprocess.Process, message: dict[str, object]) -> None:
    assert process.stdin is not None
    process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")


async def _call(
    process: asyncio.subprocess.Process, number: int, method: str, params: dict[str, object]
) -> dict[str, object]:
    assert process.stdin is not None and process.stdout is not None
    _write(process, {"id": number, "method": method, "params": params})
    await process.stdin.drain()
    async for line in process.stdout:
        with contextlib.suppress(ValueError):
            reply = json.loads(line)
            if isinstance(reply, dict) and reply.get("id") == number:
                result = reply.get("result")
                if not isinstance(result, dict):
                    raise ServiceError("Codevisor refused that.")
                return result
    raise ServiceError("Codevisor is not running.")


def _content(result: dict[str, object]) -> object:
    parts = result.get("content")
    text = "\n".join(
        str(part.get("text", ""))
        for part in (parts if isinstance(parts, list) else [])
        if isinstance(part, dict)
    )
    if result.get("isError"):
        raise ServiceError(f"Codevisor: {text[:200]}")
    try:
        value: object = json.loads(text)
    except ValueError:
        return text
    return value["result"] if isinstance(value, dict) and "result" in value else value
