"""Decides who does a piece of work, with which model, and how hard it thinks.

The order is fixed: what the person said now, then what they set for the workspace, then
their general routes. The rules are plain patterns, because a model call to decide which
model to call would cost a turn of allowance and a second of waiting on every message.
"""

import re
from collections.abc import Sequence
from contextlib import AbstractContextManager

from ray.core.addressing import Address
from ray.domain.work import Intent, Policy, RouteDecision
from ray.llm.base import ModelInfo, ProviderUnavailableError
from ray.llm.catalog import BY_NAME, label_for
from ray.llm.registry import Choice, ProviderRegistry, choosing
from ray.schemas import LimitRead, WorkspaceRead

# Only wording that clearly means it. Anything else is conversation, and the model that
# answers can still start work through a tool.
_APPS = (
    r"calculator|safari|chrome|finder|notes|reminders|calendar|music|spotify|mail|messages"
    r"|preview|photos|pages|numbers|keynote|slack|discord|notion|obsidian|xcode|maps|app"
)
_WORDING: tuple[tuple[Intent, str], ...] = (
    (
        "act",
        rf"\b(?:open|launch|start|quit|close|click|type|press|switch to)\b[^.?!]{{0,40}}"
        rf"\b(?:{_APPS})\b|\bon (?:my|the|this) (?:mac|computer|laptop|screen)\b",
    ),
    (
        "coordinate",
        r"\b(?:have|ask|tell|get|let|give|hand|send|use)\b[^.?!]{0,80}\b(?:first\s?mate|codevisor)\b",
    ),
    (
        "plan",
        r"\bbrain\s?dump\b|\b(?:make|write|draft|build|create|give me|need|work out)\s+"
        r"(?:me\s+)?(?:a|an|the|my)\s+(?:[\w-]+\s+){0,3}(?:plan|roadmap|strategy)\b"
        r"|\b(?:apply|update|revise|change|adjust|improve|rework|fix|add|put|include)\b"
        r"[^.?!]{0,80}\b(?:the|that|this|my|same|our)(?: same)? plan\b"
        r"|\bplan (?:out|this|how)\b|\bhelp me (?:plan|prioriti[sz]e)\b"
        r"|\b(?:make|turn|put|organi[sz]e)\s+(?:this|that|it|these|them|all of (?:this|that))\s+"
        r"into\s+(?:a\s+)?(?:plan|schedule|to-?do list)\b",
    ),
    (
        "repair",
        r"\b(?:fix|repair|improve|upgrade|change) (?:yourself|ray|your own|how you|the way you)\b"
        r"|\b(?:bug|problem|something wrong) (?:in|with) (?:you|ray|yourself)\b",
    ),
    (
        "design",
        r"\b(?:architect(?:ure)?|system design)\b|\bdesign (?:a|an|the) "
        r"(?:system|schema|api|database|service)\b|\b(?:race condition|deadlock|memory leak)\b",
    ),
    (
        "research",
        r"\b(?:on|from) (?:x|twitter)\b(?!\s*=)|\bwhat(?:'s| is| are) people saying\b"
        r"|\b(?:latest|breaking) (?:news|reactions?)\b",
    ),
)
_INTENTS = tuple((intent, re.compile(wording, re.IGNORECASE)) for intent, wording in _WORDING)
LONG = 1_200
"""Characters. Nobody talks for this long to ask one simple question."""


_RECALL = re.compile(
    r"\bremember\b|\bpriorit\w+|\bwhat do you know\b|\b(?:left|leave) off\b|\bcatch me up\b"
    r"|\bmy (?:\w+ )?(?:projects?|goals|courses|semester|classes)\b|\bwhat (?:am i|was i|are my)\b",
    re.IGNORECASE,
)


def recalls(message: str) -> bool:
    """Whether the answer is in what the person already said or wrote down."""
    return bool(_RECALL.search(message))


def intent_of(message: str) -> Intent:
    for intent, pattern in _INTENTS:
        if pattern.search(message):
            return intent
    return "plan" if len(message) > LONG else "chat"


def decide(
    *,
    intent: Intent,
    policy: Policy,
    address: Address,
    selected: str = "",
    workspace: WorkspaceRead | None = None,
    fallback: str = "",
) -> RouteDecision:
    """``selected`` is the provider picked in the interface, which a spoken name overrides.

    The model comes back as it was said. ``exact_model`` turns it into a real id.
    """
    route = policy.routes.get(intent)
    decision = RouteDecision(
        intent=intent,
        provider=route.provider if route else fallback,
        model=route.model if route else "",
        effort=route.effort if route else "low",
        reason=f"Your usual choice for {_KINDS[intent]}.",
    )
    if workspace is not None:
        decision.workspace_id, decision.workspace = workspace.id, workspace.name
        wanted = {key: str(value) for key, value in workspace.preferences.items() if value}
        if wanted.get("provider") in BY_NAME:
            decision.provider, decision.model = wanted["provider"], wanted.get("model", "")
            decision.pinned, decision.model_said = True, bool(wanted.get("model"))
            decision.reason = f"Set for the {workspace.name} workspace."
        if wanted.get("effort"):
            decision.effort = wanted["effort"]

    if address.named:
        named = address.named[0]
        decision.provider, decision.model = named.entry.name, named.model
        decision.pinned, decision.model_said = True, bool(named.model)
        decision.reason = f"You asked for {' and '.join(n.entry.label for n in address.named)}."
        usual = policy.routes.get("design")
        if not named.model and usual and _claude(usual.provider) and _claude(named.entry.name):
            # Another Claude account has the same models, so the one chosen for thinking holds.
            decision.model = usual.model
    elif selected in BY_NAME:
        if decision.provider != selected:
            decision.model = ""
        decision.provider, decision.pinned = selected, True
        decision.reason = f"You selected {label_for(selected)}."
    if decision.pinned and not address.effort and intent == "chat" and address.named:
        # Someone called on by name is meant to do more than say good morning.
        decision.effort = "medium"
    if address.effort:
        decision.effort = address.effort
    if not decision.pinned:
        names = policy.alternates.get(decision.provider)
        decision.alternates = list(names) if names is not None else None
    return decision


def _claude(provider: str) -> bool:
    return provider.startswith("claude_")


_KINDS: dict[Intent, str] = {
    "chat": "conversation",
    "act": "using apps on this Mac",
    "plan": "planning",
    "design": "hard design and debugging",
    "code": "implementation",
    "repair": "fixing Ray",
    "coordinate": "coordinating engineering work",
    "research": "live research",
}


def exact_model(wanted: str, models: Sequence[ModelInfo]) -> str | None:
    """The account's newest model that matches what was said. None if it has none."""
    if not wanted or any(wanted == model.id for model in models):
        return wanted
    parts = re.findall(r"\d+(?:\.\d+)?|[a-z]+", wanted.lower())
    for model in models:
        pieces = re.findall(r"\d+(?:\.\d+)?|[a-z]+", model.id.lower())
        if all(part in pieces for part in parts):
            return model.id
    if models and all(not any(char.isdigit() for char in model.id) for model in models):
        # Claude Code lists families only, and takes a full name for a given version.
        family = next((part for part in parts if any(part == m.id for m in models)), None)
        version = next((part for part in parts if part[0].isdigit()), None)
        if family and version:
            return f"claude-{family}-{version.replace('.', '-')}"
    return None


async def settle(
    decision: RouteDecision, limits: Sequence[LimitRead], registry: ProviderRegistry
) -> RouteDecision:
    """Turn what was said into what this account really has, or say that it has not."""
    entry = BY_NAME.get(decision.provider)
    if entry is None:
        return decision
    decision.budget = describe_allowance(limits)
    if not entry.takes_effort:
        decision.effort = ""
    # Every provider that takes an effort has these three, so the list is not needed.
    if not decision.model and decision.effort in ("", "low", "medium", "high"):
        return decision
    try:
        models = await registry.models(entry.name)
    except ProviderUnavailableError:
        if decision.model_said:
            raise
        models = []
    model = exact_model(decision.model, models)
    if model is None and not decision.model_said:
        # A default route names a family. If this account cannot show it, its own default
        # model does the work rather than nobody.
        decision.reason += f" It did not list {decision.model}, so this uses its default model."
        decision.model = ""
        return decision
    if model is None:
        listed = ", ".join(info.id for info in models) or "none that it would list"
        raise ProviderUnavailableError(
            f"has no model called {decision.model}. It has: {listed}", provider=entry.name
        )
    effort = exact_effort(decision.effort, model, models)
    if effort != decision.effort:
        used = effort or "its own default"
        decision.reason += f" It has no {decision.effort} effort, so this uses {used}."
    decision.model, decision.effort = model, effort
    return decision


def following(decision: RouteDecision) -> AbstractContextManager[None]:
    """Make every call inside the block follow the decision."""
    if decision.provider not in BY_NAME:
        return choosing(None)
    alternates = decision.alternates
    return choosing(
        Choice(
            provider=BY_NAME[decision.provider].name,
            model=decision.model,
            effort=decision.effort,
            pinned=decision.pinned,
            alternates=tuple(BY_NAME[name].name for name in alternates if name in BY_NAME)
            if alternates is not None
            else None,
        )
    )


_ORDER = ("low", "medium", "high", "xhigh", "max", "ultra")


def exact_effort(wanted: str, model: str, models: Sequence[ModelInfo]) -> str:
    """The nearest effort this model has that does not spend more than was asked."""
    info = next((m for m in models if m.id == model), None) or next(
        (m for m in models if m.default), models[0] if models else None
    )
    if info is None or not info.efforts or not wanted or wanted in info.efforts:
        return wanted if info is not None and info.efforts else ""
    ceiling = _ORDER.index(wanted) if wanted in _ORDER else 0
    known = [effort for effort in _ORDER[:ceiling] if effort in info.efforts]
    return known[-1] if known else ""


def describe_allowance(limits: Sequence[LimitRead]) -> str:
    current = [limit for limit in limits if not limit.expired]
    if not current:
        return "allowance unknown"
    return ", ".join(
        f"{100 - limit.used_percent:.0f}% of {limit.label.lower()} left" for limit in current
    )
