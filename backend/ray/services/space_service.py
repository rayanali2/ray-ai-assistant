"""Workspaces: where a conversation belongs, and what it may assume there."""

import re
import uuid
from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ray.db.models import Conversation, Job, Message, Workspace
from ray.llm.catalog import BY_NAME
from ray.schemas import WorkspaceRead, WorkspaceWrite
from ray.services import workspace_service
from ray.services.errors import ServiceError

RAY = "ray"
_FIRST: tuple[WorkspaceWrite, ...] = (
    WorkspaceWrite(name="General", kind="chat"),
    WorkspaceWrite(
        name="School",
        kind="school",
        aliases=["study", "studying", "university", "my courses"],
        guidance="Give an intuitive explanation first, then short hints rather than the whole "
        "solution, and offer a quick quiz. Name the exact course and problem.",
    ),
    WorkspaceWrite(
        name="Applications",
        kind="career",
        aliases=["career", "resume", "job applications", "internships", "internship"],
        guidance="Work from the person's current resume file. Never submit an application.",
    ),
    WorkspaceWrite(name="Research", kind="research"),
    WorkspaceWrite(name="Planning", kind="planning", aliases=["my week", "weekly planning"]),
    WorkspaceWrite(
        name="Ray",
        kind="ray",
        aliases=["ray itself", "yourself"],
        guidance="This is Ray's own source code. Change it only with ray.repair, which works "
        "in a separate copy.",
    ),
)


def slug_for(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "workspace"


async def listed(session: AsyncSession, user_id: uuid.UUID) -> list[WorkspaceRead]:
    """Every workspace, with the usual ones made the first time."""
    stmt = select(Workspace).where(Workspace.user_id == user_id).order_by(Workspace.created_at)
    rows = (await session.execute(stmt)).scalars().all()
    if not rows:
        session.add_all([_new(user_id, first) for first in _FIRST])
        await session.commit()
        rows = (await session.execute(stmt)).scalars().all()
    return [WorkspaceRead.model_validate(row) for row in rows if not row.archived]


def _new(user_id: uuid.UUID, data: WorkspaceWrite) -> Workspace:
    return Workspace(user_id=user_id, slug=slug_for(data.name), **data.model_dump())


async def write(session: AsyncSession, user_id: uuid.UUID, data: WorkspaceWrite) -> WorkspaceRead:
    """Make a workspace, or replace the one with this name."""
    provider = data.preferences.get("provider")
    if provider and provider not in BY_NAME:
        raise ServiceError(f"Unknown provider: {provider}.")
    if set(data.preferences) - {"provider", "model", "effort"}:
        raise ServiceError("A workspace can prefer a provider, a model and an effort.")
    if data.project:
        data.project = workspace_service.find(data.project).name
    if any(folder.startswith("/") or ".." in folder.split("/") for folder in data.note_folders):
        raise ServiceError("Name note folders by their path inside the vault.")
    await listed(session, user_id)
    row = await session.scalar(
        select(Workspace).where(Workspace.user_id == user_id, Workspace.slug == slug_for(data.name))
    )
    if row is None:
        row = _new(user_id, data)
        session.add(row)
    else:
        for key, value in data.model_dump().items():
            setattr(row, key, value)
        row.archived = False
    await session.commit()
    return WorkspaceRead.model_validate(row)


async def archive(session: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
    """Hide it. Its conversations and jobs stay."""
    await session.execute(
        update(Workspace)
        .where(Workspace.id == workspace_id, Workspace.user_id == user_id)
        .values(archived=True)
    )
    await session.commit()


def spoken_of(message: str, spaces: Sequence[WorkspaceRead]) -> WorkspaceRead | None:
    """The workspace the message clearly places itself in.

    Being mentioned is not enough for a general word like "school": it has to be where
    the work is, as in "in my school workspace" or "for school". A project's own name is
    distinctive, so it counts wherever it stands.
    """
    best: tuple[int, WorkspaceRead] | None = None
    for space in spaces:
        for name in (space.name, *space.aliases):
            words = re.escape(name.lower()).replace(r"\ ", r"\s+")
            place = (
                rf"\b(?:in|for|on|about|under|switch to|open)\s+(?:my\s+|the\s+|our\s+)?{words}\b"
                rf"|\b{words}\s+(?:workspace|project)\b"
            )
            distinctive = space.kind == "project" and len(name) > 3
            match = re.search(rf"\b{words}\b" if distinctive else place, message.lower())
            if match and space.kind != "chat" and (best is None or len(name) > best[0]):
                best = (len(name), space)
    return best[1] if best else None


async def of_conversation(
    session: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> WorkspaceRead | None:
    row = await session.scalar(
        select(Workspace)
        .join(Conversation, Conversation.workspace_id == Workspace.id)
        .where(Conversation.id == conversation_id, Workspace.user_id == user_id)
    )
    return WorkspaceRead.model_validate(row) if row and not row.archived else None


async def latest(session: AsyncSession, user_id: uuid.UUID) -> str:
    """The name of the workspace the person last spoke in. Empty if it was in none."""
    stmt = (
        select(Workspace.name)
        .select_from(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .outerjoin(Workspace, Conversation.workspace_id == Workspace.id)
        .where(Conversation.user_id == user_id)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    return await session.scalar(stmt) or ""


async def move(
    session: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID, space: WorkspaceRead
) -> None:
    await session.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
        .values(workspace_id=space.id)
    )


async def briefing(session: AsyncSession, space: WorkspaceRead) -> str:
    """What a model is told about where it is: the rules here, and recent work."""
    lines = [f"You are in {space.name}, a {space.kind} workspace."]
    if space.project:
        lines.append(f"Its code is the project {space.project}.")
    if space.guidance:
        lines.append(space.guidance)
    stmt = select(Job).where(Job.workspace_id == space.id).order_by(Job.updated_at.desc()).limit(5)
    for job in (await session.execute(stmt)).scalars():
        lines.append(f"- Work: {job.title}. {job.state.replace('_', ' ')}. {job.activity}")
    return "\n".join(lines)
