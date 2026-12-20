"""Recognises when the person says who should answer.

"Ask Grok what happened today" and "Claude, read this" name a provider, and then that
provider must be the one that answers. Only clear instructions count: mentioning a
provider ("how does Claude pricing work") is not asking for it.
"""

import re

from ray.llm.catalog import CATALOG, ProviderEntry, resolve

_NAME = "(?:{})".format(
    "|".join(
        re.escape(alias)
        for alias in sorted(
            {alias for entry in CATALOG for alias in entry.aliases}, key=len, reverse=True
        )
    )
)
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
    return read(message)[0]


def read(message: str) -> tuple[tuple[ProviderEntry, ...], str]:
    """Who was asked, and what for, without the part that says whom to ask.

    A provider that is told "ask Claude and ChatGPT which is better" tries to ask them.
    """
    for pattern in _PATTERNS:
        match = pattern.search(message)
        if match is None:
            continue
        names = re.findall(_NAME, match["who"], re.IGNORECASE)
        found = {entry.name: entry for name in names if (entry := resolve(name))}
        task = (message[: match.start()] + message[match.end() :]).strip(" \t\n,:")
        return tuple(found.values()), task or message
    return (), message
