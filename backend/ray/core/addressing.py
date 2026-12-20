"""Recognises when the person says who should answer.

"Ask Grok what happened today" and "Claude, read this" name a provider, and then that
provider must be the one that answers. Only clear instructions count: mentioning a
provider ("how does Claude pricing work") is not asking for it.
"""

import re
from dataclasses import dataclass

from ray.llm.catalog import CATALOG, ProviderEntry, resolve

_FAMILIES = {family: entry for entry in CATALOG for family in entry.families}
_VERSION = r"\d+(?:\.\d+)?"
# "Opus", "Claude Opus 5.5", "GPT 6.2 Sol": a model, and so the provider that has it.
_MODEL = (
    rf"(?:(?:claude|gpt|chat\s?gpt|codex|gemini|antigravity)[\s-]*)?(?:{_VERSION}[\s-]*)?"
    rf"(?:{'|'.join(_FAMILIES)})\b(?:[\s-]*{_VERSION})?"
)
_LEVEL = r"low|medium|extra[\s-]high|very\s+high|x-?high|high|max(?:imum)?"
_EFFORT = (
    rf"(?:\s+(?:(?:at|on|with|in|set\s+to)\s+)?(?:{_LEVEL})\b"
    r"(?:\s+(?:effort|thinking|reasoning))?)?"
)
_ALIAS = "|".join(
    re.escape(alias)
    for alias in sorted({a for entry in CATALOG for a in entry.aliases}, key=len, reverse=True)
)
_NAME = rf"(?:(?:{_MODEL}|{_ALIAS})\b{_EFFORT})"
_LIST = rf"{_NAME}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*){_NAME})*"
_OPENING = (
    r"^\s*(?:(?:hey|ok|okay)\s+)?(?:ray\b[\s,:.!-]*)?"
    r"(?:(?:please|can you|could you|would you|will you|i want you to|i'd like you to)\s+)*"
)
_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"{_OPENING}(?:ask|have|get|let|tell)\s+(?:both\s+)?(?P<who>{_LIST})\b",
        rf"{_OPENING}(?:use|delegate|hand|send|give)\s+"
        rf"(?:(?:this|that|it)\s+(?:over\s+)?to\s+)?(?P<who>{_LIST})(?=\s*(?:to\b|for\b|and\b|[,:.]|$))",
        rf"{_OPENING}(?P<who>{_NAME})\s*[,:]\s",
        rf"\b(?:with|using|via|through)\s+(?P<who>{_LIST})\s*[.?!]?\s*$",
    )
)


# Model names that are also ordinary words. "Filled with helium" asks for nobody, while
# "with helium on high", "Gemini helium" and "use helium" do.
_EVERYDAY = {"hydrogen", "helium", "carbon", "neon", "haiku", "sonnet", "fable", "sol", "terra",
             "luna"}  # fmt: skip


# What speech recognition writes for names it does not expect. Only corrected where a
# provider is being addressed, so a person called Devon keeps their name elsewhere.
_MISHEARD = {
    "grock": "Grok",
    "groc": "Grok",
    "groq": "Grok",
    "devon": "Devin",
    "claud": "Claude",
    "clawed": "Claude",
    "codecs": "Codex",
    "kodex": "Codex",
}
_HEARD = re.compile(
    rf"({_OPENING}(?:ask|have|get|use|tell)(?:ed)?\s+|^\s*)({'|'.join(_MISHEARD)})\b"
    r"(?=(?P<after>.?))",
    re.IGNORECASE,
)

_SAID_EFFORT = re.compile(
    rf"[\s,]*\b(?:and\s+)?(?:with|at|on|using|use)\s+(?:a\s+)?(?P<level>{_LEVEL})\s+"
    r"(?:effort|thinking|reasoning)\b",
    re.IGNORECASE,
)
_THINK_HARD = re.compile(
    r"\bthink\s+(?:(?:really|very|extra)\s+)?(?:hard(?:er)?|deep(?:ly|er)?|carefully)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Named:
    """Who was asked for, and which of its models, if one was named."""

    entry: ProviderEntry
    model: str = ""
    """As it was said, such as ``opus`` or ``6.2 sol``. The account's own list says
    which exact model that is."""


@dataclass(frozen=True)
class Address:
    named: tuple[Named, ...] = ()
    effort: str = ""
    task: str = ""
    """The message without the part that says whom to ask."""


def heard(message: str) -> str:
    """A spoken message with misheard provider names put right."""

    def fix(match: re.Match[str]) -> str:
        opening, name = match[1], match[2]
        if not opening.strip() and match["after"] != ",":
            return match[0]
        return (
            re.sub(r"asked(\s+)$", r"ask\1", opening, flags=re.IGNORECASE)
            + (_MISHEARD[name.lower()])
        )

    return _HEARD.sub(fix, message, count=1)


def asked_for(message: str) -> tuple[ProviderEntry, ...]:
    return tuple(named.entry for named in read(message).named)


def read(message: str) -> Address:
    """Who was asked, how hard to think, and what for.

    A provider that is told "ask Claude and ChatGPT which is better" tries to ask them,
    so the task comes back without that part.
    """
    effort = ""
    said = _SAID_EFFORT.search(message)
    if said:
        effort = _level(said["level"])
        message = (message[: said.start()] + message[said.end() :]).strip()
    elif _THINK_HARD.search(message):
        effort = "high"
    for pattern in _PATTERNS:
        match = pattern.search(message)
        if match is None:
            continue
        if pattern is _PATTERNS[-1] and match["who"].lower() in _EVERYDAY:
            continue
        found: dict[str, Named] = {}
        for words in re.findall(_NAME, match["who"], re.IGNORECASE):
            level = re.search(rf"\b({_LEVEL})\b(?:\s+\w+)?$", words, re.IGNORECASE)
            effort = effort or (_level(level[1]) if level else "")
            named = _identify(words[: level.start()] if level else words)
            if named:
                found[named.entry.name] = named
        if not found:
            continue
        task = (message[: match.start()] + message[match.end() :]).strip(" \t\n,:")
        return Address(tuple(found.values()), effort, task or message)
    return Address((), effort, message)


def _identify(words: str) -> Named | None:
    words = re.sub(r"\s+(?:at|on|with|in|set\s+to)\s*$", "", words.strip(), flags=re.IGNORECASE)
    entry = resolve(words)
    if entry is not None:
        return Named(entry)
    family = next((f for f in _FAMILIES if re.search(rf"\b{f}\b", words, re.IGNORECASE)), None)
    if family is None:
        return None
    version = re.search(_VERSION, words)
    return Named(_FAMILIES[family], f"{version[0]} {family}" if version else family)


def _level(words: str) -> str:
    level = re.sub(r"[\s-]+", "", words.lower())
    return {"extrahigh": "xhigh", "veryhigh": "xhigh", "maximum": "max"}.get(level, level)
