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
