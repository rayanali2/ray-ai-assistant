"""Resolves a role to a provider, and degrades instead of failing (ADR-0001).

Two ideas live here:

* **Roles, not one global provider.** ``agent`` answers, ``router`` classifies. They
  have different latency and quality needs, so they may be different models.
* **A chain, not a single choice.** A provider that is unconfigured, rate limited, or
  down hands off to the next one, and every hand-off is announced through the activity
  sink so the person can see who failed and who answered instead.

* **Only an allowance or a missing sign-in is handed on.** A crash, a timeout or a bad
  answer is shown as what it is, so that the person decides whether to try again.

A provider the person named is *pinned*: if it fails, the turn fails. Answering as
someone else would be a lie about who was asked (ADR-0023).
"""

import time
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, cast

import structlog

from ray.config import ProviderName, Settings, claude_profile_folders, get_settings
from ray.llm.base import (
    Chunk,
    Completion,
    CompletionRequest,
    LimitWindow,
    LLMError,
    LLMProvider,
    ModelInfo,
    NotSetUpError,
    ProviderInfo,
    ProviderUnavailableError,
    RateLimitedError,
    Usage,
)
from ray.llm.catalog import CATALOG
from ray.llm.providers.mock import MockProvider

log = structlog.get_logger()

Role = Literal["agent", "router", "delegate"]

COOLDOWN_SECONDS = (60.0, 300.0, 900.0)
"""How long a provider is passed over after its first, second and later failures in a
row, so an outage does not slow every turn. Naming the provider skips the wait."""


@dataclass(frozen=True)
class Activity:
    """Something a provider is doing, as it happens. Drives the interface."""

    provider: str
    status: Literal["started", "answering", "finished", "failed"]
    purpose: Role
    detail: str = ""


@dataclass(frozen=True)
class CallRecord:
    """One finished call, for the usage ledger."""

    provider: str
    purpose: Role
    ok: bool
    duration_ms: int
    started_at: datetime
    usage: Usage | None = None
    limits: tuple[LimitWindow, ...] = ()
    error: str = ""


_activity: ContextVar[Callable[[Activity], None] | None] = ContextVar("activity", default=None)


@dataclass(frozen=True)
class Choice:
    """Who answers, with which of its models, and how hard it thinks."""

    provider: ProviderName
    model: str = ""
    effort: str = ""
    pinned: bool = True
    """Nobody else may answer. Otherwise this is who to try first."""
    alternates: tuple[ProviderName, ...] | None = None
    """Who may take over when the allowance is spent. None leaves it to the settings."""


_choice: ContextVar[Choice | None] = ContextVar("choice", default=None)


@contextmanager
def watching(sink: Callable[[Activity], None] | None) -> Iterator[None]:
    """Report provider activity inside this block to ``sink``."""
    token = _activity.set(sink)
    try:
        yield
    finally:
        _activity.reset(token)


def pinned_provider() -> ProviderName | None:
    choice = _choice.get()
    return choice.provider if choice and choice.pinned else None


@contextmanager
def choosing(choice: Choice | None) -> Iterator[None]:
    """Follow this choice inside the block."""
    token = _choice.set(choice)
    try:
        yield
    finally:
        _choice.reset(token)


@contextmanager
def pinned_to(provider: ProviderName | None, model: str = "", effort: str = "") -> Iterator[None]:
    """Answer only with ``provider`` inside this block; no substitute if it fails."""
    with choosing(Choice(provider, model, effort) if provider else None):
        yield


def _asking(request: CompletionRequest, provider: str) -> CompletionRequest:
    """The request with the chosen model and effort, which mean nothing to anyone else."""
    choice = _choice.get()
    if choice is None or choice.provider != provider:
        return request
    return replace(
        request,
        model=request.model or choice.model,
        reasoning=request.reasoning or choice.effort,
    )


@dataclass(frozen=True)
class Degradation:
    """Recorded when a provider fails and the next one is tried."""

    failed_provider: str
    reason: str


def _build(name: ProviderName, settings: Settings) -> LLMProvider:
    """Construct one provider. Imports are local so an unused SDK is never loaded."""
    if name.endswith("_cli"):
        return _build_cli(name, settings)
    if name == "gemini":
        if not settings.gemini_api_key:
            raise NotSetUpError(
                "it is not set up. Give it a key with ./scripts/ray configure-key",
                provider="gemini",
            )
        from ray.llm.providers.gemini import GeminiProvider

        return GeminiProvider(
            settings.gemini_api_key,
            model=settings.gemini_model,
            timeout_ms=settings.gemini_timeout_ms,
            retry_attempts=settings.gemini_retry_attempts,
            fallback_models=settings.gemini_fallback_models,
        )
    if name == "ollama":
        from ray.llm.providers.ollama import OllamaProvider

        return OllamaProvider(host=settings.ollama_host, model=settings.ollama_model)
    return MockProvider(delay_seconds=settings.mock_stream_delay_seconds)


def _build_cli(name: ProviderName, settings: Settings) -> LLMProvider:
    quick, thorough = settings.cli_timeout_seconds, settings.delegation_timeout_seconds
    if name.startswith("claude_"):
        from ray.llm.providers.claude_cli import ClaudeCLIProvider

        return ClaudeCLIProvider(
            binary=settings.claude_cli_binary,
            model=settings.claude_cli_model,
            quick_model=settings.claude_cli_quick_model,
            name=name,
            config_dir=claude_profile_folders(settings.claude_profiles).get(name),
            timeout_seconds=quick,
            thorough_timeout=thorough,
        )
    if name == "codex_cli":
        from ray.llm.providers.codex_cli import CodexCLIProvider

        return CodexCLIProvider(
            binary=settings.codex_cli_binary,
            model=settings.codex_cli_model,
            timeout_seconds=quick,
            thorough_timeout=thorough,
        )
    if name == "grok_cli":
        from ray.llm.providers.grok_cli import GrokCLIProvider

        return GrokCLIProvider(
            binary=settings.grok_cli_binary,
            model=settings.grok_cli_model,
            timeout_seconds=quick,
            thorough_timeout=thorough,
        )
    if name == "devin_cli":
        from ray.llm.providers.devin_cli import DevinCLIProvider

        return DevinCLIProvider(
            binary=settings.devin_cli_binary,
            model=settings.devin_cli_model,
            timeout_seconds=quick,
            thorough_timeout=thorough,
        )
    from ray.llm.providers.antigravity_cli import AntigravityCLIProvider

    return AntigravityCLIProvider(
        binary=settings.antigravity_cli_binary,
        model=settings.antigravity_cli_model,
        timeout_seconds=quick,
        thorough_timeout=thorough,
    )


class ProviderRegistry:
    """Owns provider instances for the lifetime of the process.

    Providers are built lazily and cached: constructing a client is cheap, but doing
    it per request would leak connection pools.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._instances: dict[str, LLMProvider] = {}
        self._unavailable: dict[str, str] = {}
        self.active_provider: str | None = None
        self._answering_provider: ContextVar[str | None] = ContextVar(
            "answering_provider", default=None
        )
        self._passed_over: dict[str, tuple[float, str]] = {}
        self._failures: dict[str, int] = {}
        self._limits: dict[str, tuple[LimitWindow, ...]] = {}
        self._models: dict[str, tuple[float, list[ModelInfo]]] = {}
        self.on_call: Callable[[CallRecord], None] | None = None
        """Told about every finished call. The app points this at the usage ledger."""

    @property
    def answering_provider(self) -> str | None:
        """Last agent answer in this request/task, unlike the process-wide health field."""
        return self._answering_provider.get()

    def quota_notice(self) -> str:
        provider = self._instances.get("gemini")
        return provider.info().detail if provider is not None else ""

    # -- chain construction -------------------------------------------------

    def chain(self, role: Role = "agent") -> tuple[ProviderName, ...]:
        """Preferred provider first, then the others, deduplicated.

        ``mock`` is present only when it was chosen outright. Anything else would let
        a canned reply stand in for a model that failed.
        """
        choice = _choice.get()
        if choice is not None and choice.pinned:
            return (choice.provider,)
        settings = self._settings
        preferred = (settings.llm_router_provider if role == "router" else None) or (
            settings.llm_provider
        )
        if preferred == "mock":
            return ("mock",)
        if choice is not None and role != "router":
            preferred = choice.provider
            if choice.alternates is not None:
                return tuple(dict.fromkeys((preferred, *choice.alternates)))
        ordered = [
            preferred,
            *(
                cast(ProviderName, name.strip())
                for name in (settings.llm_fallback_provider or "").split(",")
                if name.strip()
            ),
        ]
        if settings.orchestration == "auto" and choice is None:
            # Ollama joins only if it was asked for: most machines do not run it, and
            # failing to reach it every turn would be noise.
            ordered += [
                entry.name for entry in CATALOG if entry.name != "ollama" and not entry.account_of
            ]
        return tuple(name for name in dict.fromkeys(ordered) if name != "mock")

    def register(self, name: ProviderName, provider: LLMProvider) -> None:
        """Install a provider instance directly.

        The seam that lets tests run the whole pipeline against a scripted model,
        and lets a future provider be injected without touching construction.
        """
        self._instances[name] = provider

    def get(self, name: ProviderName) -> LLMProvider:
        cached = self._instances.get(name)
        if cached is not None:
            return cached
        provider = _build(name, self._settings)
        self._instances[name] = provider
        return provider

    async def models(self, name: ProviderName) -> list[ModelInfo]:
        """The models this account lists, asked for at most once an hour."""
        read_at, models = self._models.get(name, (0.0, []))
        if not models or time.monotonic() - read_at > 3_600:
            models = await self.get(name).list_models()
            self._models[name] = (time.monotonic(), models)
        return models

    def forgive(self, name: str) -> None:
        """Stop passing over a provider, because it is being tried deliberately."""
        self._passed_over.pop(name, None)

    @property
    def one_call_per_turn(self) -> bool:
        """In auto mode the model that answers also picks its tools and whom to
        delegate to, so no separate routing call is paid for."""
        return self._settings.orchestration == "auto"

    def note_limits(self, name: str, windows: Sequence[LimitWindow]) -> None:
        if windows:
            self._limits[name] = tuple(windows)

    def _exhausted(self, name: str) -> str:
        now = datetime.now(UTC)
        for window in self._limits.get(name, ()):
            if window.used_percent >= 99.5 and window.resets_at and window.resets_at > now:
                return f"{window.label.lower()} allowance is used up"
        return ""

    def _available(
        self,
        chain: Sequence[ProviderName],
        on_degrade: Callable[[Degradation], None] | None = None,
    ) -> Iterator[LLMProvider]:
        only = len(chain) == 1
        now = time.monotonic()
        for name in chain:
            try:
                provider = self.get(name)
            except LLMError as exc:
                # Unconfigured is normal, not exceptional: no key means skip.
                self._unavailable[name] = str(exc)
                log.info("llm.provider_skipped", provider=name, reason=str(exc))
                continue
            if not only and name.endswith("_cli") and not provider.info().configured:
                self._unavailable[name] = provider.info().detail
                continue
            until, reason = self._passed_over.get(name, (0.0, ""))
            waiting = reason if until > now and not only else ""
            spent = "" if only else self._exhausted(name)
            cooldown = provider.cooldown_detail() or waiting or spent
            if cooldown:
                self._unavailable[name] = cooldown
                if on_degrade is not None:
                    on_degrade(Degradation(failed_provider=name, reason=cooldown))
                continue
            yield provider

    def _nothing_left(self, chain: Sequence[ProviderName]) -> ProviderUnavailableError:
        if len(chain) == 1:
            reason = self._unavailable.get(chain[0], "not available")
            return ProviderUnavailableError(reason, provider=chain[0])
        return ProviderUnavailableError("No connected provider could answer")

    # -- calling ------------------------------------------------------------

    async def complete(
        self,
        request: CompletionRequest,
        *,
        role: Role = "agent",
        on_degrade: Callable[[Degradation], None] | None = None,
    ) -> Completion:
        last: LLMError | None = None
        chain = self.chain(role)
        for provider in self._available(chain, on_degrade):
            call = _Call(self, provider, role)
            try:
                completion = await provider.complete(_asking(request, provider.name))
            except LLMError as exc:
                last = self._handle(exc, provider, on_degrade, call)
                if not _hands_over(exc):
                    raise
                continue
            except BaseException:
                call.failed("stopped")
                raise
            self._answered(provider, role)
            call.finished(
                Usage(
                    input_tokens=completion.input_tokens or 0,
                    cached_tokens=completion.cached_tokens or 0,
                    output_tokens=completion.output_tokens or 0,
                    model=completion.model,
                )
                if completion.input_tokens is not None
                else None
            )
            return completion
        raise last or self._nothing_left(chain)

    async def stream(
        self,
        request: CompletionRequest,
        *,
        role: Role = "agent",
        on_degrade: Callable[[Degradation], None] | None = None,
    ) -> AsyncIterator[Chunk]:
        """Stream from the first provider that works.

        Falling back mid-stream is deliberately not attempted: the user has already
        seen tokens, and restarting would duplicate them. Only a failure *before*
        the first chunk moves to the next provider.
        """
        last: LLMError | None = None
        chain = self.chain(role)
        for provider in self._available(chain, on_degrade):
            started = False
            call = _Call(self, provider, role)
            try:
                async for chunk in provider.stream(_asking(request, provider.name)):
                    call.usage = chunk.usage or call.usage
                    call.limits = chunk.limits or call.limits
                    if not started and (chunk.text or chunk.tool_calls or chunk.is_final):
                        started = True
                        self._answered(provider, role)
                        call.report("answering")
                    yield chunk
                call.finished(call.usage)
                return
            except LLMError as exc:
                handled = self._handle(exc, provider, None if started else on_degrade, call)
                if started or not _hands_over(exc):
                    raise
                last = handled
            except BaseException:
                # The person interrupted, or the client went away.
                call.failed("stopped")
                raise
        raise last or self._nothing_left(chain)

    def _answered(self, provider: LLMProvider, role: Role) -> None:
        self._passed_over.pop(provider.name, None)
        self._failures.pop(provider.name, None)
        self._unavailable.pop(provider.name, None)
        if role == "agent":
            self.active_provider = provider.name
            self._answering_provider.set(provider.name)

    def _handle(
        self,
        exc: LLMError,
        provider: LLMProvider,
        on_degrade: Callable[[Degradation], None] | None,
        call: "_Call",
    ) -> LLMError:
        log.warning("llm.provider_failed", provider=provider.name, error=str(exc))
        call.failed(str(exc))
        if _hands_over(exc):
            count = self._failures.get(provider.name, 0)
            self._failures[provider.name] = count + 1
            wait = COOLDOWN_SECONDS[min(count, len(COOLDOWN_SECONDS) - 1)]
            self._passed_over[provider.name] = (time.monotonic() + wait, str(exc))
            if on_degrade is not None:
                on_degrade(Degradation(failed_provider=provider.name, reason=str(exc)))
        return exc

    # -- introspection ------------------------------------------------------

    def describe(self, role: Role = "agent") -> list[ProviderInfo]:
        """What /health reports: the chain, and why anything in it is unusable."""
        described: list[ProviderInfo] = []
        for name in self.chain(role):
            try:
                described.append(self.get(name).info())
            except LLMError as exc:
                described.append(
                    ProviderInfo(name=name, model="", configured=False, detail=str(exc))
                )
        return described

    async def aclose(self) -> None:
        for provider in self._instances.values():
            await provider.aclose()
        self._instances.clear()


def _hands_over(exc: LLMError) -> bool:
    """Whether someone else may answer instead. A fault is not a reason: it is news."""
    return isinstance(exc, RateLimitedError | NotSetUpError)


class _Call:
    """Times one call and reports how it went, exactly once."""

    def __init__(self, registry: ProviderRegistry, provider: LLMProvider, role: Role) -> None:
        self._registry = registry
        self._provider = provider
        self._role = role
        self._started = time.perf_counter()
        self._started_at = datetime.now(UTC)
        self.usage: Usage | None = None
        self.limits: tuple[LimitWindow, ...] = ()
        self.report("started")

    def report(
        self, status: Literal["started", "answering", "finished", "failed"], detail: str = ""
    ) -> None:
        sink = _activity.get()
        if sink is not None:
            sink(Activity(self._provider.name, status, self._role, detail))

    def finished(self, usage: Usage | None) -> None:
        self.usage = usage
        self.report("finished")
        self._record(ok=True)

    def failed(self, error: str) -> None:
        self.report("failed", error)
        self._record(ok=False, error=error)

    def _record(self, *, ok: bool, error: str = "") -> None:
        self._registry.note_limits(self._provider.name, self.limits)
        if self._registry.on_call is None:
            return
        self._registry.on_call(
            CallRecord(
                provider=self._provider.name,
                purpose=self._role,
                ok=ok,
                duration_ms=int((time.perf_counter() - self._started) * 1000),
                started_at=self._started_at,
                usage=self.usage,
                limits=self.limits,
                error=error,
            )
        )


_registry: ProviderRegistry | None = None


def get_registry() -> ProviderRegistry:
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry


async def dispose_registry() -> None:
    global _registry
    if _registry is not None:
        await _registry.aclose()
        _registry = None
