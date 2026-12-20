"""Looks for credentials in text that is about to leave a private place."""

import re
from collections.abc import Iterable

_KINDS: tuple[tuple[str, str], ...] = (
    ("private key", r"-----BEGIN[ A-Z]*PRIVATE KEY-----"),
    ("AWS access key", r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    ("Google API key", r"\bAIza[A-Za-z0-9_-]{30,}"),
    ("GitHub token", r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{30,})"),
    ("Slack token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("AI provider key", r"\b(?:sk|pk|rk|xai)[-_][A-Za-z0-9_-]{16,}"),
    ("Notion token", r"\b(?:ntn|secret)_[A-Za-z0-9]{30,}"),
    ("GitLab token", r"\bglpat-[A-Za-z0-9_-]{18,}"),
    ("password in an address", r"://[^\s/:@]+:[^\s/@]{6,}@"),
    ("signed token", r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}"),
)
_PATTERNS = tuple((name, re.compile(pattern)) for name, pattern in _KINDS)


def find(text: str, known: Iterable[str] = ()) -> list[str]:
    """What kinds of secret are in the text. Never the secrets themselves.

    ``known`` are real values, such as Ray's own token, which need no pattern.
    """
    found = [name for name, pattern in _PATTERNS if pattern.search(text)]
    if any(len(value) >= 8 and value in text for value in known):
        found.append("one of Ray's own credentials")
    return found


def added_lines(diff: str) -> str:
    """Only what a change adds. A secret it removes is not a leak."""
    return "\n".join(
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
