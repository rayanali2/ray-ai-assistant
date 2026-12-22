"""The names the owner says, for the speech recogniser and for what it gets nearly right.

The hint list does most of the work. The corrections only cover spellings that are not
ordinary English, so a sentence that did not mean a name is left as it was heard. Names
that are also everyday words or people ("Devon", "clawed") are handled where Ray knows
a provider is being addressed (``ray.core.addressing``), not here.
"""

import re
from collections.abc import Sequence

NAMES: tuple[str, ...] = (
    "FirstMate",
    "Codevisor",
    "Codex",
    "Claude",
    "Waterloo",
    "Neon",
    "Antigravity",
    "Devin",
    "Grok",
    "Obsidian",
    "Instinct",
    "SleepyToken",
)

_NEAR_MISSES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rf"\b(?:{heard})(?!\w)", re.IGNORECASE), name)
    for heard, name in (
        # "The first mate" is somebody on a ship.
        (r"(?<!\bthe )(?<!\ba )(?<!\bhis )(?<!\bher )(?<!'s )first[ -]?mate", "FirstMate"),
        (r"code[ -]?v[iy][sz][oe]r|codiv[iy][sz]or", "Codevisor"),
        (r"code[ -]ex", "Codex"),
        # Boots can be anti-gravity too, so only where someone is being asked.
        (
            r"(?:(?<![^.!?] )(?<!\w )|(?<=\b(?:ask|use|let|via|did) )|(?<=\btell ))anti[ -]gravity",
            "Antigravity",
        ),
        (r"sleepy[ -]?token", "SleepyToken"),
        (r"water[ -]loo", "Waterloo"),
    )
)


def correct(text: str, own: Sequence[str] = ()) -> str:
    """Put near misses of the owner's names right.

    ``own`` are the names from this computer's settings. Initials among them ("ABC") are
    often written down as they were spelled out: "A. B. C." or "a b c".
    """
    for pattern, name in _NEAR_MISSES:
        text = pattern.sub(name, text)
    for name in own:
        if len(name) > 2 and name.isalpha() and name.isupper():
            spelled = r"\.\s?".join(name) + r"\.?|" + " ".join(name)
            text = re.sub(rf"\b(?:{spelled})(?!\w)", name, text, flags=re.IGNORECASE)
    return text
