"""What Ray knows about each provider before calling it.

Nothing here claims a provider works. Whether it is connected is decided only by a
real request having succeeded, which ``ray.services.provider_service`` records.
"""

from dataclasses import dataclass
from typing import Literal

from ray.config import ProviderName


@dataclass(frozen=True)
class ProviderEntry:
    name: ProviderName
    label: str
    plan: str
    """The account it runs on, so nobody mistakes a subscription for API credit."""
    good_at: str
    """Read by the model that decides whom to ask, so it is written for that."""
    aliases: tuple[str, ...]
    connect: str
    """The command or step that signs it in."""
    reports_limits: bool = False
    """Whether it exposes a remaining allowance. If not, the person can enter one."""
    reports_tokens: bool = True
    searches: bool = False
    """It searches the web itself, so Ray's own search tools would only get in the way."""
    projects: Literal["none", "read", "edit"] = "none"
    """What its agent may be trusted with in a project, given the sandbox it offers."""


CATALOG: tuple[ProviderEntry, ...] = (
    ProviderEntry(
        name="claude_cli",
        label="Claude",
        plan="Claude subscription, through Claude Code",
        good_at="careful writing, reasoning, code review, and changes across a codebase",
        aliases=("claude", "claude code", "anthropic"),
        connect="claude auth login",
        reports_limits=True,
        projects="edit",
    ),
    ProviderEntry(
        name="codex_cli",
        label="ChatGPT",
        plan="ChatGPT subscription, through Codex",
        good_at="implementing and debugging code, maths, and a second opinion on a design",
        aliases=("chatgpt", "chat gpt", "codex", "gpt", "openai"),
        connect="codex login",
        reports_limits=True,
        projects="edit",
    ),
    ProviderEntry(
        name="grok_cli",
        label="Grok",
        plan="Grok account, through Grok Build",
        good_at="current events, what people are saying on X, and live web search",
        aliases=("grok", "xai"),
        connect="grok login",
        searches=True,
    ),
    ProviderEntry(
        name="devin_cli",
        label="Devin",
        plan="Devin account, on its free SWE model",
        good_at="software engineering questions and planning an implementation",
        aliases=("devin", "cognition"),
        connect="devin auth login",
        reports_tokens=False,
    ),
    ProviderEntry(
        name="gemini",
        label="Gemini",
        plan="Gemini API key (separate from a Google AI Pro subscription)",
        good_at="fast conversation, summarising, and long documents",
        aliases=("gemini", "google"),
        connect="RAY_GEMINI_API_KEY in .env",
    ),
    ProviderEntry(
        name="antigravity_cli",
        label="Antigravity",
        plan="Google AI Pro, through the Antigravity CLI",
        good_at="Gemini's strongest models on a Google AI Pro plan",
        aliases=("antigravity", "anti gravity", "anti-gravity", "google ai pro"),
        connect="brew install --cask antigravity-cli, then agy login",
    ),
    ProviderEntry(
        name="ollama",
        label="Ollama",
        plan="Runs on this computer",
        good_at="private questions that must not leave this computer",
        aliases=("ollama", "local model"),
        connect="ollama serve",
    ),
)

BY_NAME: dict[str, ProviderEntry] = {entry.name: entry for entry in CATALOG}


def label_for(name: str | None) -> str:
    entry = BY_NAME.get(name or "")
    return entry.label if entry else (name or "No provider")


def resolve(value: str) -> ProviderEntry | None:
    """Find a provider from its name, its label, or what a person calls it."""
    wanted = value.strip().lower().replace("-", " ")
    for entry in CATALOG:
        if wanted in {entry.name, entry.name.replace("_", " "), entry.label.lower()}:
            return entry
        if wanted in entry.aliases:
            return entry
    return None
