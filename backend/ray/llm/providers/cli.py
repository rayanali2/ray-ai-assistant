"""Isolated, bounded subprocess transport for subscription CLI adapters."""

import asyncio
import contextlib
import json
import os
import shutil
import signal
from abc import abstractmethod
from collections.abc import AsyncIterator, Mapping
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from types import MappingProxyType

from ray.leftovers import noted
from ray.llm.base import (
    Chunk,
    Completion,
    CompletionRequest,
    LimitWindow,
    LLMError,
    LLMProvider,
    NotSetUpError,
    ProviderInfo,
    ProviderUnavailableError,
    RateLimitedError,
    Usage,
)
from ray.llm.prompted_tools import ToolCallFilter, instructions

# Matched against a CLI's own error text, which is classified and then dropped: raw
# diagnostics can contain credentials or prompts, so they never leave this module.
_SIGNED_OUT = (
    "not logged in",
    "not authenticated",
    "authentication",
    "please log in",
    "log in to",
    "sign in",
)
_OUT_OF_ALLOWANCE = ("usage limit", "rate limit", "quota", "limit reached", "too many requests")


# A vendor's API key in the environment makes its CLI bill that key, not the plan the
# person signed in with.
_API_KEYS = frozenset(
    f"{vendor}_API_KEY"
    for vendor in ("ANTHROPIC", "OPENAI", "CODEX", "XAI", "GROK", "GEMINI", "GOOGLE")
) | {"ANTHROPIC_AUTH_TOKEN", "GITHUB_TOKEN"}


class CLIProvider(LLMProvider):
    login_command = ""
    install_command = ""
    plain_text = False
    """The CLI prints its answer as it is, rather than as JSON lines."""
    last_message_only = False
    """It sends whole messages, and all but the last are remarks about its progress."""
    hold_back = 0
    """Characters to hold until it is clear they are the answer, not a remark made before
    using a tool."""
    environment: Mapping[str, str] = MappingProxyType({})
    """Added to the CLI's environment, to keep the owner's personal agent setup out."""

    def __init__(
        self,
        *,
        binary: str,
        model: str = "",
        timeout_seconds: float = 120,
        thorough_timeout: float = 600,
    ) -> None:
        self.binary = binary
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.thorough_timeout = thorough_timeout

    def info(self) -> ProviderInfo:
        found = shutil.which(self.binary) is not None
        return ProviderInfo(
            name=self.name,
            model=self.model or "CLI default",
            configured=found,
            detail="" if found else f"Not installed. {self._set_up()}",
        )

    def executable(self) -> str | None:
        binary = shutil.which(self.binary)
        return os.path.abspath(binary) if binary else None

    def _set_up(self) -> str:
        install = f"run `{self.install_command}`" if self.install_command else "install it"
        return f"In a terminal, {install}, then `{self.login_command}`."

    def not_installed(self) -> ProviderUnavailableError:
        return NotSetUpError(f"not installed. {self._set_up()}", provider=self.name)

    def unavailable(self, reason: str) -> ProviderUnavailableError:
        return NotSetUpError(
            f"{reason}. Run `{self.login_command}` in a terminal, then try again.",
            provider=self.name,
        )

    def process_environment(self) -> dict[str, str]:
        """The person's environment without Ray's own settings, which hold its secrets."""
        kept = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("RAY_") and key not in _API_KEYS
        }
        return kept | dict(self.environment)

    @abstractmethod
    def arguments(self, request: CompletionRequest) -> list[str]: ...

    @abstractmethod
    def text(self, event: dict[str, object], emitted: bool) -> str: ...

    def usage(self, event: dict[str, object]) -> Usage | None:
        """What the call cost, if this event says."""
        return None

    def limits(self, event: dict[str, object]) -> tuple[LimitWindow, ...]:
        """The remaining allowance, if this event says."""
        return ()

    def uses_tool(self, event: dict[str, object]) -> bool:
        """Whether this event shows it turning to a tool of its own."""
        return False

    def stopped_early(self, event: dict[str, object]) -> bool:
        """Whether this event says the run ended before it was finished."""
        return False

    def supports_tools(self) -> bool:
        """Through the prompt, not natively: see ``ray.llm.prompted_tools``."""
        return True

    def chosen_model(self, request: CompletionRequest) -> str:
        return request.model or self.model

    def failure(self, message: str, reason: str) -> LLMError:
        """Classify a CLI's error text without repeating it."""
        lowered = message.lower()
        if any(marker in lowered for marker in _OUT_OF_ALLOWANCE):
            return RateLimitedError("out of allowance on this plan", provider=self.name)
        if any(marker in lowered for marker in _SIGNED_OUT):
            return self.unavailable("not signed in")
        return ProviderUnavailableError(reason, provider=self.name)

    def prompt(self, request: CompletionRequest) -> str:
        system = request.system
        if request.tools:
            system = f"{system}\n\n{instructions(request.tools)}"
        return "\n\n".join(
            [f"system: {system}"]
            + [f"{message.role}: {message.content}" for message in request.messages]
        )

    def prepare(self, scratch: Path, request: CompletionRequest) -> list[str]:
        """Arguments that need a file, written to a folder that goes when the run ends."""
        return []

    async def complete(self, request: CompletionRequest) -> Completion:
        parts: list[str] = []
        completion = Completion(
            text="", provider=self.name, model=self.chosen_model(request) or "CLI default"
        )
        async for chunk in self.stream(request):
            parts.append(chunk.text)
            completion.tool_calls += chunk.tool_calls
            if chunk.usage is not None:
                completion.input_tokens = chunk.usage.input_tokens
                completion.cached_tokens = chunk.usage.cached_tokens
                completion.output_tokens = chunk.usage.output_tokens
                completion.model = chunk.usage.model or completion.model
        completion.text = "".join(parts)
        return completion

    async def stream(self, request: CompletionRequest) -> AsyncIterator[Chunk]:
        """The CLI's answer, with any tool requests lifted out of the prose."""
        if not request.tools:
            async for chunk in self._run(request):
                yield chunk
            return
        calls = ToolCallFilter(request.tools)
        async for chunk in self._run(request):
            if chunk.text:
                visible = calls.feed(chunk.text)
                if visible:
                    yield Chunk(text=visible)
            if chunk.usage is not None or chunk.limits:
                yield Chunk(usage=chunk.usage, limits=chunk.limits)
        rest, found = calls.finish()
        if rest:
            yield Chunk(text=rest)
        yield Chunk(is_final=True, tool_calls=found)

    async def _run(self, request: CompletionRequest) -> AsyncIterator[Chunk]:
        binary = await asyncio.to_thread(self.executable)
        if binary is None:
            raise self.not_installed()
        proc: asyncio.subprocess.Process | None = None
        stderr_task: asyncio.Task[None] | None = None
        diagnostics = ""

        async def drain(reader: asyncio.StreamReader) -> None:
            nonlocal diagnostics
            while data := await reader.read(4096):
                diagnostics = (diagnostics + data.decode(errors="replace"))[-8192:]

        with TemporaryDirectory(prefix="ray-chat-") as empty, ExitStack() as kept:
            try:
                async with asyncio.timeout(self.timeout_for(request)):
                    proc = await asyncio.create_subprocess_exec(
                        binary,
                        *self.prepare(Path(empty), request),
                        *self.arguments(request),
                        cwd=request.workspace or empty,
                        env=self.process_environment(),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        start_new_session=os.name == "posix",
                        limit=4 * 1024 * 1024,
                    )
                    if request.can_edit:
                        kept.enter_context(noted(proc.pid))
                    assert proc.stdin is not None and proc.stdout is not None
                    assert proc.stderr is not None
                    stderr_task = asyncio.create_task(drain(proc.stderr))
                    # A CLI that refuses to start closes its input; its exit is what matters.
                    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                        proc.stdin.write(self.prompt(request).encode())
                        await proc.stdin.drain()
                    proc.stdin.close()
                    emitted = False
                    held = ""
                    opening: str | None = "" if self.hold_back else None
                    async for line in proc.stdout:
                        if self.plain_text:
                            if line.strip() or emitted:
                                emitted = True
                                yield Chunk(text=line.decode(errors="replace"))
                            continue
                        if not line.strip():
                            continue
                        chunk, tool = self._read(line, emitted)
                        if chunk.usage is not None and not chunk.usage.model:
                            named = replace(chunk.usage, model=self.chosen_model(request))
                            chunk = replace(chunk, usage=named)
                        if tool and opening is not None:
                            opening = ""
                            emitted = False
                        if chunk.text:
                            emitted = True
                            if self.last_message_only:
                                held, chunk = chunk.text, replace(chunk, text="")
                            elif opening is not None:
                                opening += chunk.text
                                ready = len(opening) > self.hold_back
                                chunk = replace(chunk, text=opening if ready else "")
                                opening = None if ready else opening
                        if chunk.text or chunk.usage is not None or chunk.limits:
                            yield chunk
                    code = await proc.wait()
                    await stderr_task
                    if code or not emitted:
                        raise self.failure(diagnostics, f"stopped without an answer (exit {code})")
                    if held or opening:
                        yield Chunk(text=held or opening or "")
                    yield Chunk(is_final=True)
            except TimeoutError as exc:
                raise ProviderUnavailableError(
                    f"no answer within {self.timeout_for(request):.0f} seconds",
                    provider=self.name,
                ) from exc
            except (OSError, ValueError) as exc:
                raise ProviderUnavailableError("could not be started", provider=self.name) from exc
            finally:
                if proc is not None and proc.returncode is None:
                    # macOS answers "not permitted" for a group whose processes have all ended.
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        if os.name == "posix":
                            os.killpg(proc.pid, signal.SIGKILL)
                        else:
                            proc.kill()
                    await proc.wait()
                if stderr_task is not None:
                    stderr_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await stderr_task

    def _read(self, line: bytes, emitted: bool) -> tuple[Chunk, bool]:
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError) as exc:
            raise self.failure(
                line.decode(errors="replace"), "sent something other than JSON"
            ) from exc
        if not isinstance(event, dict):
            raise ProviderUnavailableError("sent an unexpected event", provider=self.name)
        if (
            event.get("is_error")
            or event.get("type") in {"error", "turn.failed"}
            or event.get("error")
        ):
            raise self.failure(json.dumps(event), "reported an error")
        if self.stopped_early(event):
            raise ProviderUnavailableError(
                "stopped before it finished its answer", provider=self.name
            )
        text = self.text(event, emitted)
        if any(marker in text.lower()[:200] for marker in ("not logged in", "please log in")):
            raise self.unavailable("not signed in")
        chunk = Chunk(text=text, usage=self.usage(event), limits=self.limits(event))
        return chunk, self.uses_tool(event)

    async def report(self, *args: str) -> object:
        """What the CLI says about the account itself, as JSON. None if it would not say."""
        binary = await asyncio.to_thread(self.executable)
        return await self.ask(binary, *args) if binary else None

    async def ask(self, binary: str, *args: str) -> object:
        text = await self.listing(binary, *args)
        try:
            report: object = json.loads(text)
        except ValueError:
            return None
        return report

    async def listing(self, binary: str, *args: str) -> str:
        """What a command prints about the account. Empty if it fails."""
        # One empty folder for every reading: a CLI can keep a cache for each folder it
        # has ever been started in.
        cwd = Path(gettempdir()) / "ray-limits"
        await asyncio.to_thread(cwd.mkdir, exist_ok=True)
        proc: asyncio.subprocess.Process | None = None
        try:
            async with asyncio.timeout(30):
                proc = await asyncio.create_subprocess_exec(
                    binary,
                    *args,
                    cwd=cwd,
                    env=self.process_environment(),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                output, _ = await proc.communicate()
        except (OSError, TimeoutError):
            return ""
        finally:
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        return output.decode(errors="replace")

    def timeout_for(self, request: CompletionRequest) -> float:
        if request.timeout_seconds is not None:
            return request.timeout_seconds
        return self.timeout_seconds if request.effort == "quick" else self.thorough_timeout


def number(source: object, key: str) -> int:
    """Read a token count out of someone else's JSON."""
    value = source.get(key) if isinstance(source, dict) else None
    return int(value) if isinstance(value, int | float) else 0
