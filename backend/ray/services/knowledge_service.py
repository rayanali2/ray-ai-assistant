"""Brings the second brain into a turn: the few excerpts that match, or nothing."""

import re
import uuid
from dataclasses import dataclass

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


async def relevant(
    session: AsyncSession, user_id: uuid.UUID, message: str, settings: Settings
) -> Notes:
    budget = settings.obsidian_context_chars
    if not budget:
        return Notes()
    adapter = await vault(session, user_id)
    if adapter is None:
        return Notes()
    found = await adapter.search(_ADDRESS.sub("", message), limit=3)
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
