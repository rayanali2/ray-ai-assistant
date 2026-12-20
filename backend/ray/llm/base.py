"""The only interface the rest of Ray knows about a model (ADR-0001).

Nothing outside ``ray/llm/`` may import a vendor SDK, so adding a provider later is
a new file here and an environment variable — never a change to an agent.
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class LLMMessage:
    role: Role
    content: str


@dataclass(frozen=True)
class ToolSpec:
    """A tool as the *model* sees it (ADR-0010).

    Deliberately not the tool itself: no callable, no credentials, nothing that could
    be invoked from here. ``parameters`` is JSON Schema, which is the one description
    format every provider's function calling accepts.
    """

    name: str
    description: str
    parameters: dict[str, object]


@dataclass(frozen=True)
class ToolCall:
    """A tool the model asked for. Whether it *runs* is not the model's decision
    (ADR-0014) — that is the Tool Manager's."""

    name: str
    arguments: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class CompletionRequest:
    """A provider-neutral request.

    ``system`` is separate from ``messages`` because providers disagree about where
    system instructions belong; each adapter places it correctly.
    """

    messages: Sequence[LLMMessage]
    system: str = ""
    temperature: float = 0.7
    max_output_tokens: int | None = None
    tools: Sequence[ToolSpec] = ()
    """Offered, never required: a provider without function calling ignores these and
    the caller falls back to something deterministic (ADR-0017)."""
    effort: Literal["quick", "thorough"] = "quick"
    """Conversation is quick. Delegated work is thorough: each adapter may then use
    its stronger model, which costs more of the plan's allowance."""
    model: str = ""
    """One of the provider's own model ids. Empty leaves the choice to its settings."""
    reasoning: str = ""
    """How hard to think, in the provider's own terms. Empty follows ``effort``."""
    workspace: Path | None = None
    """A directory the provider's own agent may work in. None keeps it in an empty one."""
    can_edit: bool = False
    """Whether it may change files there. Only ever set after the user approved it."""
    timeout_seconds: float | None = None
    """For work that takes longer than an answer."""


@dataclass(frozen=True)
class Usage:
    """What one call cost, as the provider reported it. Never guessed."""

    input_tokens: int = 0
    """Everything sent, cached or not."""
    cached_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


@dataclass(frozen=True)
class LimitWindow:
    """One allowance and when it refills, e.g. Claude's five-hour session."""

    key: str
    label: str
    used_percent: float
    resets_at: datetime | None = None


@dataclass(frozen=True)
class Chunk:
    """One streamed fragment. ``text`` may be empty on the final bookkeeping chunk."""

    text: str = ""
    is_final: bool = False
    tool_calls: tuple["ToolCall", ...] = ()
    usage: Usage | None = None
    limits: tuple[LimitWindow, ...] = ()


@dataclass
class Completion:
    text: str
    provider: str
    model: str
    # Populated only when the request offered tools and the model asked for one.
    tool_calls: tuple[ToolCall, ...] = ()
    # None when the provider does not report usage; not every free tier does.
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None


class LLMError(Exception):
    """Base class for provider failures.

    The distinction that matters to the orchestrator is whether trying a different
    provider could help, which is what ``is_retryable`` answers.
    """

    is_retryable = False

    def __init__(self, message: str, *, provider: str = "") -> None:
        super().__init__(message)
        self.provider = provider


class ProviderUnavailableError(LLMError):
    """The provider is not configured, not reachable, or down."""

    is_retryable = True


class NotSetUpError(ProviderUnavailableError):
    """Not installed, not signed in, or no key. It cannot answer until that changes."""


class RateLimitedError(LLMError):
    """The plan's allowance is spent, or a free tier said no."""

    is_retryable = True


class ProviderRequestError(LLMError):
    """The request itself was rejected. Retrying elsewhere would fail the same way."""

    is_retryable = False


@dataclass(frozen=True)
class ModelInfo:
    """A model the signed-in account can really use, as its own CLI lists it."""

    id: str
    label: str = ""
    efforts: tuple[str, ...] = ()
    default: bool = False


@dataclass(frozen=True)
class ProviderInfo:
    name: str
    model: str
    configured: bool
    # Populated when ``configured`` is False, so /health can say *why*.
    detail: str = ""


class LLMProvider(ABC):
    """Implemented once per vendor."""

    name: str = "unknown"

    @abstractmethod
    async def complete(self, request: CompletionRequest) -> Completion:
        """Return the whole answer. Used for short internal calls, not chat."""

    @abstractmethod
    def stream(self, request: CompletionRequest) -> AsyncIterator[Chunk]:
        """Yield the answer as it is produced."""

    @abstractmethod
    def info(self) -> ProviderInfo:
        """Describe this provider without calling it."""

    def supports_tools(self) -> bool:
        """Whether the adapter can carry tool definitions (Phase 4 uses this)."""
        return False

    async def read_limits(self) -> list[LimitWindow]:
        """Ask for the remaining allowance without spending any of it.

        Empty when the provider has no supported way to report one, which is the
        normal case. An empty answer must be shown as unknown, not as zero.
        """
        return []

    async def list_models(self) -> list[ModelInfo]:
        """What this account can choose from. Empty when the provider will not say."""
        return []

    def cooldown_detail(self) -> str:
        """Nonempty while every model is cooling down; the registry must skip it."""
        return ""

    async def aclose(self) -> None:
        """Release any client resources. Overridden where there is a connection."""
        return None


@dataclass
class StreamAccumulator:
    """Collects a stream into a final answer.

    Shared by every caller that needs both the live tokens and the complete text,
    so the two can never disagree.
    """

    parts: list[str] = field(default_factory=list)

    def add(self, chunk: Chunk) -> None:
        if chunk.text:
            self.parts.append(chunk.text)

    @property
    def text(self) -> str:
        return "".join(self.parts)
