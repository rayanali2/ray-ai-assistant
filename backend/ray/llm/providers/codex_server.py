"""Conversation through one warm ``codex app-server``, so an answer shows as it is written.

``codex exec`` starts a process for every call and prints only whole messages. The app
server keeps running, streams each word, and takes Ray's own tools. A tool the model asks
for is still only a request (ADR-0014): the turn waits, the caller gets the same
``ToolCall`` any provider returns, and what Ray sends back is the result it decided on.

``--ignore-user-config`` does not exist here, so everything the owner's Codex settings
could add is switched off by name, and a thread that comes back with more than it was
given is not used. Whatever goes wrong before a turn starts is ``ServerGoneError``, which
sends the caller back to ``codex exec``.
"""

import asyncio
import contextlib
import json
import os
import re
import signal
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import structlog

from ray.llm.base import (
    Chunk,
    CompletionRequest,
    LimitWindow,
    LLMError,
    LLMMessage,
    ProviderUnavailableError,
    ToolCall,
    ToolSpec,
    Usage,
)

log = structlog.get_logger()

IDLE_SECONDS = 600.0
"""How long the process stays after its last turn."""
RESULT_SECONDS = 120.0
"""How long a turn waits for a tool's result. A slower tool is answered in a new turn."""
READY_SECONDS = 240.0
"""How long a thread opened for the next message is kept."""
REST_SECONDS = 300.0
"""How long ``codex exec`` is used after the app server would not start."""
_START_SECONDS = 15.0
# After the model has finished asking, its calls arrive together. Without the event that
# says it has finished, a little longer. One that comes later still is not lost.
_SETTLED, _UNSURE = 0.03, 0.3

# Beyond what ``codex exec`` turns off: what the app server reads from the owner's config,
# and the notes on folders, skills and permissions that a coding session needs.
_FEATURES = ("memories", "multi_agent_v2", "code_mode_host", "view_image", "sleep_tool")
_SETTINGS = (
    'model_provider="openai"',
    'web_search="disabled"',
    "notify=[]",
    "project_doc_max_bytes=0",
    "skills.include_instructions=false",
    "skills.bundled.enabled=false",
    "include_environment_context=false",
    "include_permissions_instructions=false",
    "include_apps_instructions=false",
    "include_collaboration_mode_instructions=false",
    'history.persistence="none"',
    "thread_unload_delay_secs=0",
)
# The catalogue gives each model a script runner, helpers and an editor of its own.
# A thread is opened before anyone knows what it will be asked, so this never changes.
# Ray's own instructions are the first message in it.
_BASE = "You are Ray, one person's assistant. Follow the instructions you are given next."
_BARE: dict[str, object] = {
    "tool_mode": None,
    "multi_agent_version": None,
    "experimental_supported_tools": [],
    "apply_patch_tool_type": None,
    "shell_type": "disabled",
    "supports_search_tool": False,
    # What a tool returns is cut at this length. Ray's tools already keep to their own.
    "truncation_policy": {"mode": "tokens", "limit": 100_000},
}
_UNHEARD = ("thread/started", "rawResponseItem/completed", "turn/moderationMetadata")


class ServerGoneError(Exception):
    """The app server did not start, speaks something else, or ended."""


@dataclass(frozen=True)
class Failure:
    """Why a turn failed, in Codex's own terms, for the provider to classify."""

    message: str
    kind: str = ""
    status: int = 0


@dataclass(frozen=True)
class _Kind:
    """What is fixed when a thread opens."""

    model: str
    effort: str
    tools: tuple[ToolSpec, ...]


@dataclass(eq=False)
class _Turn:
    thread: str
    kind: _Kind
    names: Mapping[str, str]
    """The tools it was offered: the name Codex accepts, and Ray's."""
    id: str = ""
    finished: bool = False
    dropped: bool = False
    events: "asyncio.Queue[dict[str, Any] | None]" = field(default_factory=asyncio.Queue)


@dataclass(eq=False)
class _Waiting:
    """A turn whose tool calls are with Ray."""

    turn: _Turn
    task: "asyncio.Task[Any] | None"
    request: CompletionRequest
    calls: tuple[object, ...]
    expiry: asyncio.TimerHandle | None = None


@dataclass
class CodexServer:
    """Owns the process. Each request gets its own thread, and hears only that thread."""

    environment: Callable[[], dict[str, str]]
    catalogue: Callable[[str], Awaitable[str]]
    """Codex's list of models, as JSON."""
    disabled: Sequence[str]
    scope: str
    failure: Callable[[Failure], LLMError]
    parse_limits: Callable[[object], list[LimitWindow]]
    idle_seconds: float = IDLE_SECONDS

    def __post_init__(self) -> None:
        self._lock = asyncio.Lock()
        self._process: asyncio.subprocess.Process | None = None
        self._folder: TemporaryDirectory[str] | None = None
        self._reader: asyncio.Task[None] | None = None
        self._closing: asyncio.Task[None] | None = None
        self._idle: asyncio.TimerHandle | None = None
        self._number = 0
        self._replies: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._turns: dict[str, _Turn] = {}
        self._waiting: list[_Waiting] = []
        self._ready: _Turn | None = None
        self._ready_expiry: asyncio.TimerHandle | None = None
        self._opening: asyncio.Task[None] | None = None
        self._efforts: dict[str, str] = {}
        self._default_model = ""
        self._limits: tuple[LimitWindow, ...] = ()
        self._resting_until = 0.0
        self._stale = False

    # -- one request ---------------------------------------------------------

    async def stream(
        self, binary: str, request: CompletionRequest, *, model: str, seconds: float
    ) -> AsyncGenerator[Chunk]:
        """The answer as it is written, or the tools it asks for."""
        until = time.monotonic() + seconds
        turn: _Turn | None = None
        try:
            try:
                async with asyncio.timeout(seconds):
                    turn = self._resume(request) or await self._begin(binary, request, model)
            except TimeoutError as exc:
                raise _too_slow(seconds) from exc
            usage: Usage | None = None
            total: Usage | None = None
            calls: list[tuple[object, ToolCall]] = []
            asked_all = False
            remarks: set[str] = set()
            begun: set[str] = set()
            unfinished = ""
            remark = ""
            shown = False
            while True:
                left = until - time.monotonic()
                patience = (_SETTLED if asked_all else _UNSURE) if calls else left
                try:
                    event = await asyncio.wait_for(turn.events.get(), max(patience, 0))
                except TimeoutError as exc:
                    if not calls:
                        raise _too_slow(seconds) from exc
                    self._park(turn, request, tuple(number for number, _ in calls))
                    turn = None
                    yield Chunk(usage=usage, limits=self._limits)
                    yield Chunk(is_final=True, tool_calls=tuple(call for _, call in calls))
                    return
                if event is None:
                    raise ServerGoneError("ended during a turn")
                method, params = event["method"], event["params"]
                item = params.get("item") or {}
                if method == "item/started" and item.get("type") == "agentMessage":
                    if item.get("phase") == "commentary":
                        remarks.add(item["id"])
                elif method == "item/agentMessage/delta":
                    name, text = params["itemId"], params["delta"]
                    if text and name not in remarks:
                        gap = "\n\n" if shown and name not in begun else ""
                        begun.add(name)
                        unfinished, shown = name, True
                        yield Chunk(text=gap + text)
                elif method == "item/completed" and item.get("type") == "agentMessage":
                    unfinished = ""
                    text = item.get("text") or ""
                    if item["id"] in remarks or item.get("phase") == "commentary":
                        remark = text
                    elif text and item["id"] not in begun:
                        gap, shown = "\n\n" if shown else "", True
                        yield Chunk(text=gap + text)
                elif method == "item/tool/call":
                    arguments = params.get("arguments")
                    calls.append(
                        (
                            event["id"],
                            ToolCall(
                                name=turn.names[params["tool"]],
                                arguments=arguments if isinstance(arguments, dict) else {},
                            ),
                        )
                    )
                elif method == "rawResponse/completed":
                    asked_all = True
                    usage = _plus(usage, params.get("usage"), turn.kind.model)
                elif method == "thread/tokenUsage/updated":
                    total = _plus(None, params["tokenUsage"]["total"], turn.kind.model)
                elif method == "error":
                    await self._check(params, midway=bool(unfinished or calls))
                elif method == "turn/completed":
                    turn.finished = True
                    ended = params["turn"]
                    if ended.get("status") == "failed":
                        raise self._failed(ended.get("error"))
                    if ended.get("status") != "completed":
                        raise ProviderUnavailableError("stopped before it finished its answer")
                    if not shown and not remark:
                        raise ProviderUnavailableError("stopped without an answer")
                    if not shown:
                        yield Chunk(text=remark)
                    if request.tools:
                        self._make_ready(turn.kind)
                    yield Chunk(usage=usage or total, limits=self._limits)
                    yield Chunk(is_final=True)
                    return
        except (KeyError, TypeError, AttributeError) as exc:
            raise ServerGoneError("sent something unexpected") from exc
        finally:
            # Only writes, never waits: this also runs while a cancelled request unwinds.
            if turn is not None:
                self._drop(turn)

    async def _begin(self, binary: str, request: CompletionRequest, model: str) -> _Turn:
        await self._ensure(binary)
        model = model or self._default_model
        effort = request.reasoning or (
            "low" if request.effort == "quick" else self._efforts.get(model, "low")
        )
        kind = _Kind(model, effort, tuple(request.tools))
        turn = self._take_ready(kind) or await self._open(kind)
        turn.finished = False
        try:
            earlier, last = _split(request.messages)
            if request.system:
                earlier = [LLMMessage("system", request.system), *earlier]
            if earlier:
                items = [_item(message) for message in earlier]
                await self._ask("thread/inject_items", {"threadId": turn.thread, "items": items})
            begun = await self._ask(
                "turn/start",
                {
                    "threadId": turn.thread,
                    "input": [{"type": "text", "text": last, "text_elements": []}],
                    "effort": effort,
                    "summary": "none",
                },
            )
            turn.id = str(begun["turn"]["id"])
        except BaseException as exc:
            self._drop(turn)
            if isinstance(exc, KeyError | TypeError):
                raise ServerGoneError("did not say which turn it began") from exc
            raise
        return turn

    async def _open(self, kind: _Kind) -> _Turn:
        """An empty thread that can do nothing but answer and ask for Ray's tools."""
        if self._folder is None:
            raise ServerGoneError("ended")
        names = _names(kind.tools)
        # Read each time, because the owner can add a server while this process runs.
        config = (await self._ask("config/read", {"includeLayers": False})).get("config")
        servers = config.get("mcp_servers") if isinstance(config, dict) else None
        opened = await self._ask(
            "thread/start",
            {
                "ephemeral": True,
                "cwd": self._folder.name,
                "environments": [],
                "sandbox": "read-only",
                "approvalPolicy": "never",
                "model": kind.model,
                "serviceTier": "default",
                "baseInstructions": _BASE,
                "developerInstructions": self.scope,
                "config": {
                    "mcp_servers": {name: {"enabled": False} for name in servers or {}},
                    "model_reasoning_effort": kind.effort,
                },
                "dynamicTools": [
                    {
                        "type": "function",
                        "name": name,
                        "description": tool.description,
                        "inputSchema": tool.parameters or {"type": "object", "properties": {}},
                    }
                    for name, tool in zip(names, kind.tools, strict=True)
                ],
                "experimentalRawEvents": True,
            },
        )
        thread = opened.get("thread")
        if (
            not isinstance(thread, dict)
            or thread.get("ephemeral") is not True
            or thread.get("environments") != []
            or opened.get("approvalPolicy") != "never"
            or (opened.get("sandbox") or {}).get("type") != "readOnly"
        ):
            raise ServerGoneError("opened a thread with more than it was given")
        # Nothing runs in it yet, so there is nothing to stop.
        turn = _Turn(str(thread["id"]), kind, names, finished=True)
        self._turns[turn.thread] = turn
        self._stay()
        return turn

    # -- the next message ----------------------------------------------------

    def _make_ready(self, kind: _Kind) -> None:
        """Open a thread like this one for the next message. Codex connects to the model
        while a thread opens, which otherwise takes most of a second of every answer."""
        if self._opening is None or self._opening.done():
            self._opening = asyncio.create_task(self._open_ready(kind))

    async def _open_ready(self, kind: _Kind) -> None:
        self._drop_ready()
        with contextlib.suppress(ServerGoneError, KeyError):
            self._ready = await self._open(kind)
            loop = asyncio.get_running_loop()
            self._ready_expiry = loop.call_later(READY_SECONDS, self._drop_ready)

    def _take_ready(self, kind: _Kind) -> _Turn | None:
        turn = self._ready
        if turn is None or turn.kind != kind or turn.thread not in self._turns:
            return None
        self._ready = None
        if self._ready_expiry is not None:
            self._ready_expiry.cancel()
        return turn

    def _drop_ready(self) -> None:
        if self._ready_expiry is not None:
            self._ready_expiry.cancel()
        turn, self._ready = self._ready, None
        if turn is not None:
            self._drop(turn)

    # -- a tool's result -----------------------------------------------------

    def _park(self, turn: _Turn, request: CompletionRequest, calls: tuple[object, ...]) -> None:
        """Keep the turn for the results. Whoever asked gives them in its next request."""
        waiting = _Waiting(turn, asyncio.current_task(), request, calls)
        self._waiting.append(waiting)
        loop = asyncio.get_running_loop()
        waiting.expiry = loop.call_later(RESULT_SECONDS, self._give_up, waiting)
        if waiting.task is not None:
            # Whoever asked is finished, so no result is coming, e.g. one needs approval.
            waiting.task.add_done_callback(lambda _: self._give_up(waiting))

    def _give_up(self, waiting: _Waiting) -> None:
        if waiting in self._waiting:
            self._waiting.remove(waiting)
            self._drop(waiting.turn)
        if waiting.expiry is not None:
            waiting.expiry.cancel()

    def _resume(self, request: CompletionRequest) -> _Turn | None:
        """The turn this request goes on with: the same task, asking the same thing, with
        one more message for each call."""
        task = asyncio.current_task()
        for waiting in self._waiting:
            before = waiting.request
            size = len(before.messages)
            results = request.messages[size:]
            if (
                waiting.task is task
                and len(results) == len(waiting.calls)
                and all(message.role == "user" for message in results)
                and list(request.messages[:size]) == list(before.messages)
                and replace(request, messages=()) == replace(before, messages=())
            ):
                self._waiting.remove(waiting)
                if waiting.expiry is not None:
                    waiting.expiry.cancel()
                for number, message in zip(waiting.calls, results, strict=True):
                    content = [{"type": "inputText", "text": message.content}]
                    self._write(
                        {"id": number, "result": {"contentItems": content, "success": True}}
                    )
                return waiting.turn
        return None

    def _drop(self, turn: _Turn) -> None:
        """Stop the turn if it still runs, and let Codex forget the thread."""
        if turn.dropped:
            return
        turn.dropped = True
        if turn.id or turn.finished:
            self._forget(turn)
        # Otherwise its id is on the way, and ``_heard`` stops it when it comes.
        self._stay()

    def _forget(self, turn: _Turn) -> None:
        self._turns.pop(turn.thread, None)
        if not turn.finished:
            self._send("turn/interrupt", {"threadId": turn.thread, "turnId": turn.id})
        self._send("thread/unsubscribe", {"threadId": turn.thread})

    # -- faults --------------------------------------------------------------

    async def _check(self, params: dict[str, Any], *, midway: bool) -> None:
        """Codex retries by itself, for up to half a minute. Say so sooner where it cannot
        help: signed out, or already part of the way through an answer it would repeat."""
        if not params.get("willRetry"):
            return
        if midway:
            raise ProviderUnavailableError("lost the connection in the middle of its answer")
        failure = _failure(params.get("error"))
        if failure.status == 401:
            account = await self._ask("account/read", {"refreshToken": False})
            if account.get("account") is None:
                raise self._failed(params.get("error"))

    def _failed(self, error: object) -> LLMError:
        # The process holds on to the account it started with. The next one looks again.
        self._stale = True
        return self.failure(_failure(error))

    # -- the process ---------------------------------------------------------

    @property
    def resting(self) -> bool:
        return time.monotonic() < self._resting_until

    async def _ensure(self, binary: str) -> None:
        async with self._lock:
            if self._stale:
                self._drop_ready()
                if not self._turns:
                    await self._stop()
            if self._process is not None and self._process.returncode is None:
                return
            await self._stop()
            try:
                async with asyncio.timeout(_START_SECONDS):
                    await self._start(binary)
                self._stay()
            except (OSError, ValueError, TimeoutError, ServerGoneError) as exc:
                self._resting_until = time.monotonic() + REST_SECONDS
                await self._stop()
                raise ServerGoneError("did not start") from exc
            except BaseException:
                await self._stop()
                raise

    async def _start(self, binary: str) -> None:
        self._stale = False
        self._folder = TemporaryDirectory(prefix="ray-codex-")
        catalogue = Path(self._folder.name) / "models.json"
        catalogue.write_text(self._bare(await self.catalogue(binary)))
        arguments = ["app-server"]
        for feature in (*self.disabled, *_FEATURES):
            arguments += ["--disable", feature]
        for setting in (*_SETTINGS, f"model_catalog_json={json.dumps(str(catalogue))}"):
            arguments += ["-c", setting]
        self._process = await asyncio.create_subprocess_exec(
            binary,
            *arguments,
            cwd=self._folder.name,
            env=self.environment(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=os.name == "posix",
            limit=8 * 1024 * 1024,
        )
        self._reader = asyncio.create_task(self._read(self._process))
        await self._ask(
            "initialize",
            {
                "clientInfo": {"name": "ray", "version": "1"},
                "capabilities": {
                    "experimentalApi": True,
                    "requestAttestation": False,
                    "optOutNotificationMethods": list(_UNHEARD),
                },
            },
        )
        self._write({"method": "initialized"})

    def _bare(self, listed: str) -> str:
        """Codex's own catalogue, without the tools it gives each model."""
        catalogue = json.loads(listed)
        models = catalogue.get("models") if isinstance(catalogue, dict) else None
        if not isinstance(models, list) or not models:
            raise ServerGoneError("listed no models")
        for model in models:
            model.update(_BARE)
        self._efforts = {
            str(model.get("slug")): str(model.get("default_reasoning_level") or "low")
            for model in models
        }
        offered = [model for model in models if model.get("visibility") == "list"] or models
        first = min(offered, key=lambda model: model.get("priority", 1_000))
        self._default_model = str(first.get("slug"))
        return json.dumps(catalogue)

    async def _read(self, process: asyncio.subprocess.Process) -> None:
        assert process.stdout is not None
        try:
            async for line in process.stdout:
                message = json.loads(line)
                if isinstance(message, dict):
                    self._heard(message)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("codex.app_server_unreadable", error=type(exc).__name__)
        finally:
            # It ended, or can no longer be understood. Either way nobody is answered.
            _end(process)
            if self._process is process:
                self._process = None
                for reply in self._replies.values():
                    if not reply.done():
                        reply.set_exception(ServerGoneError("ended"))
                self._replies.clear()
                for turn in self._turns.values():
                    turn.events.put_nowait(None)
                self._turns.clear()

    def _heard(self, message: dict[str, Any]) -> None:
        method, number = message.get("method"), message.get("id")
        if method is None:
            reply = self._replies.pop(number, None) if isinstance(number, int) else None
            if reply is not None and not reply.done():
                reply.set_result(message)
            return
        params = message["params"] if isinstance(message.get("params"), dict) else {}
        turn = self._turns.get(str(params.get("threadId")))
        if number is not None:
            wanted = method == "item/tool/call" and turn is not None and not turn.dropped
            if not wanted or turn is None or params.get("tool") not in turn.names:
                # Codex asks to be allowed something. In conversation that is never given.
                refusal = {"code": -32601, "message": "Ray does not answer this."}
                self._write({"id": number, "error": refusal})
                return
        if method == "account/rateLimits/updated":
            limits = params.get("rateLimits")
            if isinstance(limits, dict) and limits.get("limitId") in (None, "codex"):
                self._limits = tuple(self.parse_limits(params)) or self._limits
        elif turn is not None:
            if method == "turn/started" and not turn.id:
                turn.id = str(params["turn"]["id"])
                if turn.dropped:
                    self._forget(turn)
            turn.events.put_nowait({"id": number, "method": method, "params": params})

    async def _ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        reply: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        number = self._send(method, params, reply)
        try:
            answer = await reply
        finally:
            self._replies.pop(number, None)
        result = answer.get("result")
        if not isinstance(result, dict):
            # Its own words can repeat the request, so only the method is kept.
            raise ServerGoneError(f"refused {method}")
        return result

    def _send(
        self,
        method: str,
        params: dict[str, Any],
        reply: "asyncio.Future[dict[str, Any]] | None" = None,
    ) -> int:
        self._number += 1
        if reply is not None:
            if self._process is None:
                raise ServerGoneError("ended")
            self._replies[self._number] = reply
        self._write({"id": self._number, "method": method, "params": params})
        return self._number

    def _write(self, message: dict[str, Any]) -> None:
        if self._process is not None and self._process.stdin is not None:
            with contextlib.suppress(OSError, RuntimeError):
                self._process.stdin.write(json.dumps(message).encode() + b"\n")

    # -- closing -------------------------------------------------------------

    def _stay(self) -> None:
        """Close some minutes after the last turn. A turn in progress puts that off."""
        if self._idle is not None:
            self._idle.cancel()
        loop = asyncio.get_running_loop()
        self._idle = loop.call_later(self.idle_seconds, self._rest)

    def _rest(self) -> None:
        if self._turns:
            self._stay()
        else:
            self._closing = asyncio.create_task(self.aclose())

    async def aclose(self) -> None:
        async with self._lock:
            await self._stop()

    async def _stop(self) -> None:
        if self._opening is not None:
            self._opening.cancel()
        self._drop_ready()
        for waiting in self._waiting:
            if waiting.expiry is not None:
                waiting.expiry.cancel()
        self._waiting.clear()
        if self._idle is not None:
            self._idle.cancel()
        process, reader, folder = self._process, self._reader, self._folder
        if process is not None:
            if process.stdin is not None:
                process.stdin.close()  # it leaves by itself when its input ends
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), 1)
            _end(process)
            await process.wait()
        if reader is not None:
            await asyncio.wait([reader], timeout=1)
            reader.cancel()
        if folder is not None:
            await asyncio.to_thread(folder.cleanup)
        self._process = self._reader = self._folder = None


def _end(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()


def _too_slow(seconds: float) -> ProviderUnavailableError:
    return ProviderUnavailableError(f"no answer within {seconds:.0f} seconds")


def _failure(error: object) -> Failure:
    """Codex names the reason, or wraps the status the service gave."""
    if not isinstance(error, dict):
        return Failure("")
    info = error.get("codexErrorInfo")
    kind, status = info if isinstance(info, str) else "", 0
    if isinstance(info, dict) and info:
        kind, detail = next(iter(info.items()))
        code = detail.get("httpStatusCode") if isinstance(detail, dict) else None
        status = code if isinstance(code, int) else 0
    return Failure(str(error.get("message") or ""), kind, status)


def _plus(usage: Usage | None, said: object, model: str) -> Usage | None:
    if not isinstance(said, dict):
        return usage
    before = usage or Usage(model=model)

    def count(key: str) -> int:
        value = said.get(key)
        return int(value) if isinstance(value, int | float) else 0

    return Usage(
        input_tokens=before.input_tokens + count("inputTokens"),
        cached_tokens=before.cached_tokens + count("cachedInputTokens"),
        output_tokens=before.output_tokens + count("outputTokens"),
        model=model,
    )


def _names(tools: Sequence[ToolSpec]) -> dict[str, str]:
    """Ray's names have dots in them, which the model's own format does not allow."""
    names: dict[str, str] = {}
    for tool in tools:
        plain = name = re.sub(r"[^A-Za-z0-9_-]", "_", tool.name)[:60]
        extra = 2
        while name in names:
            name, extra = f"{plain}_{extra}", extra + 1
        names[name] = tool.name
    return names


def _split(messages: Sequence[LLMMessage]) -> tuple[Sequence[LLMMessage], str]:
    """What was said before, and the message to answer."""
    if messages and messages[-1].role == "user":
        return messages[:-1], messages[-1].content
    return messages, "Go on."


def _item(message: LLMMessage) -> dict[str, Any]:
    role = "developer" if message.role == "system" else message.role
    kind = "output_text" if role == "assistant" else "input_text"
    return {
        "type": "message",
        "role": role,
        "content": [{"type": kind, "text": message.content}],
    }
