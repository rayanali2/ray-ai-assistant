import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ray.db.base import Base, TimestampMixin, uuid_pk


class Workspace(Base, TimestampMixin):
    """A lasting place to talk and work: one project, course, or area of life.

    It points at things that already exist (a repository, folders of notes). It holds
    no copy of them.
    """

    __tablename__ = "workspaces"
    __table_args__ = (UniqueConstraint("user_id", "slug", name="uq_workspace_slug"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    slug: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    aliases: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    """What the person calls it out loud."""
    project: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    """The folder name of its repository, one of ``workspace_service.projects()``."""
    note_folders: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    """Vault folders to look in first."""
    guidance: Mapped[str] = mapped_column(Text, default="", nullable=False)
    preferences: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    """Optional ``provider``, ``model`` and ``effort``, which win over the general routes."""
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Job(Base, TimestampMixin):
    """One piece of delegated work, from request to evidence.

    The row is the only record of the work's state. Whoever carries it out (a CLI that
    Ray starts, FirstMate, SleepyToken) is referred to from here, so a restart can ask
    what became of it instead of starting it twice.
    """

    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("user_id", "request_key", name="uq_job_request_key"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True, index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    """The same request submitted twice is one job."""

    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    request: Mapped[str] = mapped_column(Text, nullable=False)
    """The person's own words, never rewritten."""
    contract: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    route: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    state: Mapped[str] = mapped_column(String(20), default="queued", nullable=False, index=True)
    activity: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    """What it is doing, or why it stopped, in one line."""
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    runner: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    """Which Ray process holds the job. Empty when none does."""
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_system: Mapped[str] = mapped_column(String(30), default="", nullable=False)
    external_id: Mapped[str] = mapped_column(String(200), default="", nullable=False, index=True)

    directory: Mapped[str] = mapped_column(Text, default="", nullable=False)
    branch: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    result: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    """Diff summary, checks with their real outcomes, links. Facts, not claims."""
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
