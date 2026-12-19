"""Finds the few paragraphs of an Obsidian vault that bear on a question.

Notes are split at their headings and ranked with BM25, so what leaves this machine is
a matching section and never a whole note by default, let alone a whole vault. The
ranking is lexical on purpose: it needs no model, no index to maintain, and a person
can see why an excerpt was chosen.
"""

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

MAX_NOTE_BYTES = 1_000_000
EXCERPT_CHARS = 700

_WORD = re.compile(r"[a-z0-9][a-z0-9+#.]*[a-z0-9+#]|[a-z0-9]", re.IGNORECASE)
_HEADING = re.compile(r"^#{1,6}\s+(?P<title>.+?)\s*#*$")
_COMMON = frozenset(
    """a about all also am an and any are as ask at be been but by can could did do does for from
    get give had has have he her him his how i if in into is it its just know latest let like
    make me more most my need new not now of on or our out please say she should so some
    tell than that the their them then there these they this those to up us use using was we
    were what when where which who why will with would you your""".split()
)
# Vaults collect pasted keys. These never leave, whatever was asked.
_SECRETS = re.compile(
    r"""-----BEGIN[ A-Z]*PRIVATE\ KEY-----.*?(?:-----END[ A-Z]*PRIVATE\ KEY-----|\Z)
    |\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|xox[abpr]|glpat|ntn|secret)[-_][A-Za-z0-9_-]{12,}
    |\bAIza[A-Za-z0-9_-]{30,}|\bAKIA[A-Z0-9]{16}\b|\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9._-]+
    |(?<=://)[^\s/:@]+:[^\s/@]+(?=@)
    |(?:pass(?:word|phrase|code)|api[ _-]?key|access[ _-]?token|client[ _-]?secret)
     ["'*`]*\s*[:=]\s*["'*`]*[^\s"'`]+""",
    re.IGNORECASE | re.DOTALL | re.VERBOSE,
)


@dataclass(frozen=True)
class Excerpt:
    path: str
    name: str
    heading: str
    text: str
    score: float
    coverage: float
    """How much of the question's distinctive vocabulary this section contains, 0 to 1."""


@dataclass
class _Section:
    path: str
    name: str
    heading: str
    text: str
    terms: Counter[str]
    length: int


@dataclass
class _Note:
    modified: float
    sections: list[_Section] = field(default_factory=list)


def redact(text: str) -> str:
    return _SECRETS.sub("[removed]", text)


def terms(text: str) -> list[str]:
    found = (word.lower().strip(".") for word in _WORD.findall(text))
    return [_stem(word) for word in found if word not in _COMMON and len(word) > 1]


def _stem(word: str) -> str:
    """Just enough to match "deadlines" with "deadline"."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


class VaultIndex:
    """An in-memory index that rereads only the notes that changed."""

    def __init__(self, root: Path, exclude: Sequence[str] = ()) -> None:
        self.root = root
        self._exclude = {name.strip("/").lower() for name in exclude}
        self._notes: dict[str, _Note] = {}

    def allows(self, path: Path) -> bool:
        """Inside the vault, not hidden, and not in an excluded folder."""
        try:
            relative = path.resolve().relative_to(self.root.resolve())
        except ValueError:
            return False
        return not any(
            part.startswith(".") or part.lower() in self._exclude for part in relative.parts
        )

    def refresh(self) -> None:
        seen: set[str] = set()
        for path in self.root.rglob("*.md"):
            if not self.allows(path):
                continue
            key = str(path.relative_to(self.root))
            try:
                stat = path.stat()
                if stat.st_size > MAX_NOTE_BYTES:
                    continue
                seen.add(key)
                known = self._notes.get(key)
                if known is None or known.modified != stat.st_mtime:
                    text = path.read_text(encoding="utf-8", errors="replace")
                    self._notes[key] = _Note(stat.st_mtime, _split(key, path.stem, text))
            except OSError:
                continue
        for gone in set(self._notes) - seen:
            del self._notes[gone]

    def __len__(self) -> int:
        return len(self._notes)

    def search(self, query: str, *, limit: int = 5) -> list[Excerpt]:
        wanted = list(dict.fromkeys(terms(query)))
        sections = [section for note in self._notes.values() for section in note.sections]
        if not wanted or not sections:
            return []
        average = sum(section.length for section in sections) / len(sections) or 1.0
        weight: dict[str, float] = {}
        for term in wanted:
            containing = sum(1 for section in sections if term in section.terms)
            weight[term] = math.log(1 + (len(sections) - containing + 0.5) / (containing + 0.5))
        total = sum(weight.values())

        ranked: list[Excerpt] = []
        for section in sections:
            score = matched = 0.0
            for term in wanted:
                count = section.terms.get(term, 0)
                if not count:
                    continue
                matched += weight[term]
                damp = 1.2 * (0.25 + 0.75 * section.length / average)
                score += weight[term] * count * 2.2 / (count + damp)
            if score:
                ranked.append(
                    Excerpt(
                        path=section.path,
                        name=section.name,
                        heading=section.heading,
                        text=redact(_clip(section.text, wanted)),
                        score=round(score, 2),
                        coverage=round(matched / total, 2),
                    )
                )
        ranked.sort(key=lambda excerpt: excerpt.score, reverse=True)
        return ranked[:limit]


def _split(path: str, name: str, text: str) -> list[_Section]:
    if text.startswith("---\n"):
        _, _, text = text[4:].partition("\n---")
    sections: list[_Section] = []
    heading, lines = "", list[str]()

    def close() -> None:
        body = "\n".join(lines).strip()
        if not body and not heading:
            return
        counts = Counter(terms(body))
        # A note's name and headings say what it is about better than any one mention.
        for term in terms(f"{Path(path).with_suffix('')} {heading}".replace("/", " ")):
            counts[term] += 2
        sections.append(_Section(path, name, heading, body, counts, max(1, sum(counts.values()))))

    in_code = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        match = None if in_code else _HEADING.match(line)
        if match:
            close()
            heading, lines = match["title"], []
        else:
            lines.append(line)
    close()
    return sections


def _clip(text: str, wanted: Sequence[str]) -> str:
    """The part of a long section nearest to what was asked."""
    if len(text) <= EXCERPT_CHARS:
        return text
    paragraphs = text.split("\n")
    targets = set(wanted)
    best = max(
        range(len(paragraphs)), key=lambda i: len(targets.intersection(terms(paragraphs[i])))
    )
    start = end = best
    size = len(paragraphs[best])
    while size < EXCERPT_CHARS and (start > 0 or end < len(paragraphs) - 1):
        if end < len(paragraphs) - 1:
            end += 1
            size += len(paragraphs[end]) + 1
        if start > 0 and size < EXCERPT_CHARS:
            start -= 1
            size += len(paragraphs[start]) + 1
    return "\n".join(paragraphs[start : end + 1])[: EXCERPT_CHARS + 100].strip()


_indexes: dict[tuple[str, tuple[str, ...]], VaultIndex] = {}


def open_vault(root: Path, exclude: Sequence[str]) -> VaultIndex:
    """One index per vault for the life of the process."""
    key = (str(root), tuple(exclude))
    if key not in _indexes:
        _indexes[key] = VaultIndex(root, exclude)
    return _indexes[key]
