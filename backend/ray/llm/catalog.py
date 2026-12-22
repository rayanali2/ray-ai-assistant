"""What Ray knows about each provider before calling it.

Nothing here claims a provider works. Whether it is connected is decided only by a
real request having succeeded, which ``ray.services.provider_service`` records.
"""

import shutil
from dataclasses import dataclass, replace
from typing import Literal, cast

from ray.config import ProviderName, claude_profile_folders, get_settings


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
    spends_allowance: bool = True
    """Whether what Ray asks of it draws on that allowance. A free model answers without."""
    reports_limits: bool = False
    """Whether it exposes a remaining allowance. If not, the person can enter one."""
    allowance: str = ""
    """What the vendor publishes about the plan's limit, for one Ray cannot read.

    Only facts from the vendor's own pages. No figure is given where none is published.
    """
    allowance_url: str = ""
    """Where that account's real remaining allowance is shown."""
    reports_tokens: bool = True
    searches: bool = False
    """It searches the web itself, so Ray's own search tools would only get in the way."""
    projects: Literal["none", "read", "edit"] = "none"
    """What its agent may be trusted with in a project, given the sandbox it offers."""
    families: tuple[str, ...] = ()
    """Model names people say. Which exact model that is comes from the account's own list."""
    takes_effort: bool = True
    """Whether it can be told how hard to think."""
    account_of: str = ""
    """Set on another account with the same vendor. It is never used unless it was named,
    or the person listed it as an alternate."""


_VENDORS: tuple[ProviderEntry, ...] = (
    ProviderEntry(
        name="claude_cli",
        label="Claude",
        plan="Claude subscription, through Claude Code",
        good_at="careful writing, reasoning, code review, and changes across a codebase",
        aliases=("claude", "claude code", "anthropic"),
        connect="claude auth login",
        reports_limits=True,
        projects="edit",
        families=("opus", "sonnet", "haiku", "fable"),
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
        families=("astra", "sol", "terra", "luna"),
    ),
    ProviderEntry(
        name="grok_cli",
        label="Grok",
        plan="X Premium, through Grok Build",
        good_at="current events, what people are saying on X, and live web search",
        aliases=("grok", "xai"),
        connect="grok login",
        # Only through a separate tool that reads the same account.
        reports_limits=shutil.which("quota-axi") is not None,
        allowance=""
        if shutil.which("quota-axi")
        else (
            "One weekly allowance shared by every Grok product. xAI publishes no fixed size. "
            "To see what is left, open grok in a terminal and type /usage."
        ),
        allowance_url="https://docs.grok.com/grok/faq",
        searches=True,
    ),
    ProviderEntry(
        name="devin_cli",
        takes_effort=False,
        label="Devin",
        plan="Devin Teams, on a model that is free on this plan",
        good_at="software engineering questions and planning an implementation",
        aliases=("devin", "cognition"),
        connect="devin auth login",
        allowance=(
            "Ray uses a Devin model that costs nothing on your plan, so it answers even when "
            "this is used up. Paid models draw on this quota."
        ),
        reports_limits=True,
        spends_allowance=False,
        allowance_url="https://app.devin.ai/settings/usage",
        reports_tokens=False,
    ),
    ProviderEntry(
        name="gemini",
        takes_effort=False,
        label="Gemini",
        plan="Gemini API key (separate from a Google AI Pro subscription)",
        good_at="fast conversation, summarising, and long documents",
        aliases=("gemini", "google"),
        connect="RAY_GEMINI_API_KEY in .env",
        allowance=(
            "This runs on an API key, not on Google AI Pro. Google sets its limits by model "
            "and shows them in AI Studio."
        ),
        allowance_url="https://ai.google.dev/gemini-api/docs/rate-limits",
    ),
    ProviderEntry(
        name="antigravity_cli",
        label="Antigravity",
        plan="Google AI Pro, through the Antigravity CLI",
        good_at="hard questions for Gemini Neon, a larger model than the Gemini above",
        aliases=(
            "antigravity",
            "anti gravity",
            "anti-gravity",
            "google ai pro",
        ),
        connect="brew install --cask antigravity-cli, then agy login",
        reports_limits=True,
        families=("neon", "carbon", "helium", "hydrogen"),
    ),
    ProviderEntry(
        name="ollama",
        takes_effort=False,
        label="Ollama",
        plan="Runs on this computer",
        good_at="private questions that must not leave this computer",
        aliases=("ollama", "local model"),
        connect="ollama serve",
    ),
)


def _accounts(profiles: list[str]) -> tuple[ProviderEntry, ...]:
    """The vendors, with any further Claude accounts beside the first."""
    claude = _VENDORS[0]
    extra = []
    for name, folder in claude_profile_folders(profiles).items():
        words = name.removeprefix("claude_").removesuffix("_cli").replace("_", " ")
        extra.append(
            replace(
                claude,
                name=cast(ProviderName, name),
                label=f"{words.title()} Claude",
                aliases=(f"{words} claude", f"claude {words}", f"my {words} claude"),
                connect=f"CLAUDE_CONFIG_DIR={folder} claude auth login",
                families=(),
                account_of=claude.name,
            )
        )
    return (claude, *extra, *_VENDORS[1:])


CATALOG: tuple[ProviderEntry, ...] = _accounts(get_settings().claude_profiles)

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
