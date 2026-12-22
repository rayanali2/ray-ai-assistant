"""Brings the second brain into a turn: the few excerpts that match, or nothing."""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import Settings
from ray.domain.enums import IntegrationType
from ray.integrations.knowledge import ObsidianAdapter
from ray.services import integration_service
from ray.services.errors import ServiceError

MIN_COVERAGE = 0.6
"""A section must contain most of the question's distinctive vocabulary."""

_ADDRESS = re.compile(r"^\s*(?:hey\s+|ok(?:ay)?\s+)?ray\b[\s,:.!-]*", re.IGNORECASE)


@dataclass(frozen=True)
class Notes:
    text: str = ""
    sources: tuple[str, ...] = ()


async def vault(session: AsyncSession, user_id: uuid.UUID) -> ObsidianAdapter | None:
    """The connected vault: an integration from Settings, or ``RAY_OBSIDIAN_VAULT``."""
    fallback = integration_service.IntegrationAdapterConfig(
        type=IntegrationType.KNOWLEDGE, provider="obsidian"
    )
    try:
        adapter = await integration_service.resolve_adapter(
            session, user_id, IntegrationType.KNOWLEDGE, "obsidian", fallback=fallback
        )
    except ServiceError:
        return None
    return adapter if isinstance(adapter, ObsidianAdapter) and adapter.vault_path else None


DEEP_CHARS = 8_000
"""Enough for a plan or a piece of work to rest on the real notes."""


async def relevant(
    session: AsyncSession,
    user_id: uuid.UUID,
    message: str,
    settings: Settings,
    *,
    folders: Sequence[str] = (),
    deep: bool = False,
) -> Notes:
    """``folders`` are a workspace's own notes, where a weaker match is still on topic."""
    budget = settings.obsidian_context_chars
    if not budget:
        return Notes()
    adapter = await vault(session, user_id)
    if adapter is None:
        return Notes()
    question = _ADDRESS.sub("", message)
    if deep:
        return await _gather(adapter, question, folders, max(budget, DEEP_CHARS))
    found = await adapter.search(question, limit=3, folders=folders)
    if not found.ok:
        return Notes()
    blocks: list[str] = []
    sources: list[str] = []
    for match in found.data["matches"]:
        # Notes go to a third party, so one shared word is not enough to send one. The
        # model can still look something up deliberately with ``knowledge.search``.
        if match["coverage"] < MIN_COVERAGE or match["matched"] < 2 or not match["preview"]:
            continue
        title = f"{match['name']}: {match['heading']}" if match["heading"] else match["name"]
        block = f"### {title}\n{match['preview']}"
        if len(block) > budget:
            break
        budget -= len(block)
        blocks.append(block)
        sources.append(match["path"])
    return Notes("\n\n".join(blocks), tuple(dict.fromkeys(sources)))


INDEX = "AI Context.md"
"""A note at the top of the vault that says which notes answer what. Where the owner keeps
one it finds the right notes better than any search for the words of a question."""
INDEXED_CHARS = 3_000
_LINK = re.compile(r"\[\[([^\]|#]+)")
_PLAIN = frozenset(
    "about and any are ask can current did does for from give have how know last left let listen"
    " look make me my now of off our please remember tell that the their them then there these"
    " they this was we were what when where which who why with you your".split()
)


_SCHOOL = re.compile(
    r"\b(?:semesters?|courses?|class(?:es)?|terms?|exams?|school|marks|grades)\b", re.I
)


def _stems(text: str) -> set[str]:
    return {
        word[:5].rstrip("s")
        for word in re.findall(r"[a-z0-9]+", text.lower())
        if len(word) > 2 and word not in _PLAIN
    }


async def recalled(
    session: AsyncSession, user_id: uuid.UUID, question: str, settings: Settings
) -> Notes:
    """What the notes say when someone asks what they themselves told or decided.

    Follows the vault's own index first, and searches for the rest of the room.
    """
    if not settings.obsidian_context_chars:
        return Notes()
    adapter = await vault(session, user_id)
    if adapter is None:
        return Notes()
    index = await adapter.get_note(INDEX)
    asked = _stems(_ADDRESS.sub("", question))
    if _SCHOOL.search(question):
        asked |= _stems("university study")
    rows = [
        row
        for row in (index.data["content"] if index.ok else "").splitlines()
        if row.startswith("|") and _LINK.search(row)
    ]

    def fitting(wanted: set[str]) -> list[str]:
        scored = [(len(wanted & _stems(row)), row) for row in rows]
        return [row for score, row in sorted(scored, key=lambda s: -s[0]) if score][:3]

    # Without a subject, as in "where did we leave off?", it is about what is going on.
    best = fitting(asked) or fitting(_stems("active status"))
    blocks: list[str] = []
    sources: list[str] = []
    budget = DEEP_CHARS
    # The first note of each fitting row, before the second of any.
    links = [_LINK.findall(row) for row in best]
    order = [row[n] for n in range(2) for row in links if len(row) > n]
    for link in dict.fromkeys(order):
        path = link if link.endswith(".md") else f"{link}.md"
        note = await adapter.get_note(path)
        if not note.ok or budget < 400:
            continue
        text = str(note.data["content"])[: min(INDEXED_CHARS, budget)].strip()
        budget -= len(text)
        blocks.append(f"### [{path}]\n{text}")
        sources.append(path)
    if budget > 1_000:
        more = await _gather(adapter, question, (), budget)
        blocks += [more.text] if more.text else []
        sources += more.sources
    return Notes("\n\n".join(blocks), tuple(dict.fromkeys(sources)))


async def _gather(
    adapter: ObsidianAdapter, question: str, folders: Sequence[str], budget: int
) -> Notes:
    """The best sections for each part of a long request, each with where it came from.

    A brain dump is about several things. Searched for as one question it matches
    nothing well, so every sentence is looked up by itself.
    """
    parts = [part for part in re.split(r"(?<=[.?!])\s+|\n+", question) if len(part.split()) > 3]
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for part in (question, *parts[:24]):
        for where in dict.fromkeys((tuple(folders), ())):
            found = await adapter.search(part, limit=4, folders=where)
            for match in found.data.get("matches", []) if found.ok else []:
                # Outside the workspace's own folders the usual bar for relevance applies.
                needed = 0.3 if where else MIN_COVERAGE
                if match["coverage"] < needed or match["matched"] < 2 or not match["preview"]:
                    continue
                key = (match["path"], match["heading"])
                weight = match["score"] * match["coverage"] * (1.5 if where else 1)
                if weight > best.get(key, {}).get("weight", 0):
                    best[key] = {**match, "weight": weight}
    blocks: list[str] = []
    sources: list[str] = []
    for match in sorted(best.values(), key=lambda match: -match["weight"]):
        place = f"{match['path']} > {match['heading']}" if match["heading"] else match["path"]
        block = f"### [{place}]\n{match['preview']}"
        if len(block) > budget:
            continue
        budget -= len(block)
        blocks.append(block)
        sources.append(match["path"])
    return Notes("\n\n".join(blocks), tuple(dict.fromkeys(sources)))
