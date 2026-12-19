"""The event vocabulary of a streamed turn (ADR-0007)."""

import uuid
from dataclasses import dataclass, field
from typing import Literal

from ray.core.contracts import TraceStage


@dataclass(frozen=True)
class TraceStreamEvent:
    """A pipeline step that has just happened. Recorded by the code that did it."""

    stage: TraceStage
    detail: dict[str, object] = field(default_factory=dict)
    event: Literal["trace"] = "trace"


@dataclass(frozen=True)
class TokenEvent:
    text: str
    event: Literal["token"] = "token"


@dataclass(frozen=True)
class ToolStreamEvent:
    """A tool starting or finishing, while the turn is still running."""

    tool: str
    status: Literal["running", "completed", "failed"]
    event: Literal["tool"] = "tool"


@dataclass(frozen=True)
class ProviderEvent:
    """What a real provider is doing right now (ADR-0018).

    ``failed`` followed by another provider's ``started`` is a fallback, and the
    interface says so.
    """

    provider: str
    label: str
    status: Literal["started", "answering", "finished", "failed"]
    purpose: Literal["agent", "router", "delegate"]
    detail: str = ""
    event: Literal["provider"] = "provider"


@dataclass(frozen=True)
class ApprovalEvent:
    """ADR-0014: a side-effecting call awaiting consent."""

    invocation_id: uuid.UUID
    tool: str
    payload: dict[str, object]
    event: Literal["approval"] = "approval"


@dataclass(frozen=True)
class ErrorEvent:
    """Mid-stream failure. Delivered as an event, not an HTTP status — the status
    line was already sent when the stream opened."""

    message: str
    retryable: bool = False
    event: Literal["error"] = "error"


@dataclass(frozen=True)
class DoneEvent:
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    agent_name: str
    speech_text: str
    duration_ms: int
    event: Literal["done"] = "done"


StreamEvent = (
    TraceStreamEvent
    | TokenEvent
    | ToolStreamEvent
    | ProviderEvent
    | ApprovalEvent
    | ErrorEvent
    | DoneEvent
)
