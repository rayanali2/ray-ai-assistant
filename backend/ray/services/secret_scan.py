"""Looks for credentials in text that is about to leave an isolated folder."""

import re
from collections.abc import Iterable

_KINDS = {
    "private key": r"-----BEGIN[ A-Z]*PRIVATE KEY-----",
    "access token": r"\b(?:[spr]k|gh[pos]|github_pat|xox[abpr]|glpat|ntn)[-_][A-Za-z0-9_-]{16,}",
    "Google API key": r"\bAIza[A-Za-z0-9_-]{30,}",
    "AWS access key": r"\bAKIA[A-Z0-9]{16}\b",
    "signed token": r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+",
    "password in an address": r"://[^\s/:@]+:[^\s/@]{6,}@",
}
_PATTERNS = {name: re.compile(pattern) for name, pattern in _KINDS.items()}


def find(text: str, known: Iterable[str] = ()) -> list[str]:
    """Names of the kinds of secret in ``text``, never their values.

    ``known`` are exact values that must not appear, such as Ray's own settings.
    """
    found = [name for name, pattern in _PATTERNS.items() if pattern.search(text)]
    if any(len(value) >= 8 and value in text for value in known):
        found.append("one of Ray's own secrets")
    return found
