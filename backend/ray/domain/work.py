"""The vocabulary of delegated work, shared by services, the runner and the API."""

import uuid
from datetime import time
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Intent = Literal["chat", "act", "plan", "design", "code", "repair", "coordinate", "research"]
Effort = Literal["low", "medium", "high", "xhigh"]
JobKind = Literal["project", "repair", "plan", "firstmate", "codevisor", "night"]
JobState = Literal[
    "queued", "running", "paused", "interrupted", "needs_you", "done", "failed", "cancelled"
]
JobAction = Literal["pause", "resume", "cancel"]
JobStage = Literal[
    "draft",
    "approved",
    "queued",
    "submitted",
    "acknowledged",
    "working",
    "waiting",
    "paused",
    "interrupted",
    "done",
    "failed",
    "cancelled",
]
"""How far a job has really come, by the evidence saved with it. ``state`` only says whether
Ray is following it, which is not the same as somebody working on it."""

LIVE: tuple[JobState, ...] = ("queued", "running")
"""Someone should be working on it."""
WAITING: tuple[JobState, ...] = ("paused", "interrupted", "needs_you")
"""It stopped, and can go on."""
FINISHED: tuple[JobState, ...] = ("done", "failed", "cancelled")


class Route(BaseModel):
    """Who does a kind of work by default. Empty means the provider's own default."""

    provider: str
    model: str = Field(default="", max_length=120)
    effort: Effort = "medium"


def _default_routes() -> dict[Intent, Route]:
    # Families the accounts resolve to their newest model, so a new model needs no change
    # here. Conversation wants the quickest good answer; tool work wants a model that
    # follows tools well; hard problems get the strongest model, thinking harder.
    return {
        # Luna answers sooner but ignores Ray's tools, so conversation uses Astra.
        "chat": Route(provider="codex_cli", model="astra", effort="low"),
        "act": Route(provider="codex_cli", model="astra", effort="low"),
        "plan": Route(provider="codex_cli", model="astra", effort="medium"),
        "design": Route(provider="claude_cli", model="opus", effort="high"),
        "code": Route(provider="codex_cli", model="astra", effort="medium"),
        "repair": Route(provider="codex_cli", effort="medium"),
        "coordinate": Route(provider="claude_cli", model="sonnet", effort="medium"),
        "research": Route(provider="grok_cli", effort="medium"),
    }


class RouteDecision(BaseModel):
    """Who does this turn or job, with what, and why. One decision, stored as it was made."""

    intent: Intent = "chat"
    provider: str = ""
    """A profile, not a vendor: two accounts with one vendor are two of these."""
    model: str = ""
    """The exact id given to the provider. Empty is the provider's own default."""
    effort: str = ""
    pinned: bool = False
    """The person named it. Nobody else may do it."""
    model_said: bool = False
    """The person or the workspace named the model, so no other model may stand in."""
    alternates: list[str] | None = None
    workspace_id: uuid.UUID | None = None
    workspace: str = ""
    access: Literal["chat", "project", "night"] = "chat"
    """What the work may touch: nothing but Ray's own approved tools, one separate
    checkout, or an isolated copy with no network."""
    context: list[str] = Field(default_factory=list)
    """The notes it was given, by path."""
    budget: str = ""
    """The allowance left when it was decided, in words."""
    session: str = ""
    """The provider's own session or the job that can be continued."""
    reason: str = ""


class NightPolicy(BaseModel):
    """When unused allowance that is about to expire may go to approved work."""

    enabled: bool = False
    paused: bool = False
    lead_hours: float = Field(default=6, ge=1, le=12)
    """How long before a confirmed weekly reset a run may begin."""
    stop_minutes: int = Field(default=10, ge=1, le=60)
    """How long before the reset all work must have stopped."""
    idle_minutes: int = Field(default=45, ge=5, le=720)
    fresh_minutes: int = Field(default=20, ge=1, le=120)
    """A reading older than this is treated as unknown, and unknown means no run."""
    max_minutes: int = Field(default=90, ge=5, le=360)
    quiet_from: time = time(22, 0)
    """Weekday hours in which a run may begin. At the weekend only idleness counts."""
    quiet_until: time = time(8, 0)
    providers: list[str] = Field(default_factory=lambda: ["codex_cli", "claude_cli"])
    release: dict[str, float] = Field(default_factory=dict)
    """Percent to leave unspent even in the last hours, by provider. Default 5."""

    @field_validator("release")
    @classmethod
    def _percentages(cls, value: dict[str, float]) -> dict[str, float]:
        if any(not 0 <= percent <= 100 for percent in value.values()):
            raise ValueError("What is left unspent is a percentage from 0 to 100.")
        return value


DEFAULT_ALTERNATES: dict[str, list[str]] = {
    "codex_cli": ["claude_cli", "antigravity_cli"],
    "claude_cli": ["codex_cli", "antigravity_cli"],
    "antigravity_cli": ["claude_cli", "codex_cli"],
    "grok_cli": ["antigravity_cli", "codex_cli"],
    "gemini": ["codex_cli", "claude_cli"],
}
"""Never a fault, only a spent allowance or a missing sign-in, moves work to these."""


class Policy(BaseModel):
    """What the person decided about routing and allowances. Only they change it."""

    routes: dict[Intent, Route] = Field(default_factory=lambda: _default_routes())
    reserves: dict[str, float] = Field(
        default_factory=lambda: {"codex_cli": 20.0, "claude_cli": 15.0, "antigravity_cli": 15.0}
    )
    """Percent of the week's allowance that background work must leave alone."""
    short_reserve: float = Field(default=10, ge=0, le=90)
    """The same, for the five-hour window."""
    alternates: dict[str, list[str]] = Field(default_factory=lambda: dict(DEFAULT_ALTERNATES))
    """Who may take over work when an allowance is confirmed spent or a sign-in is missing,
    in order. An empty list for an account: its work waits."""
    night: NightPolicy = Field(default_factory=NightPolicy)

    @field_validator("reserves")
    @classmethod
    def _percentages(cls, value: dict[str, float]) -> dict[str, float]:
        if any(not 0 <= percent <= 100 for percent in value.values()):
            raise ValueError("A reserve is a percentage from 0 to 100.")
        return value

    @field_validator("routes")
    @classmethod
    def _complete(cls, value: dict[Intent, Route]) -> dict[Intent, Route]:
        return _default_routes() | value
