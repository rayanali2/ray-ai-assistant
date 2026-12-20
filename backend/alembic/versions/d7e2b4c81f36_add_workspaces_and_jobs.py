"""add workspaces and durable jobs

Additive: two new tables and one nullable column. Existing rows are not changed, and
the previous version of Ray runs against this schema.

Revision ID: d7e2b4c81f36
Revises: c41d7a90be52
Create Date: 2026-12-19 23:50:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d7e2b4c81f36"
down_revision: str | None = "c41d7a90be52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _stamps() -> list[sa.Column[object]]:
    return [
        sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)
        for name in ("created_at", "updated_at")
    ]


def _json(name: str) -> sa.Column[object]:
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=False)


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=60), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        _json("aliases"),
        sa.Column("project", sa.String(length=120), nullable=False),
        _json("note_folders"),
        sa.Column("guidance", sa.Text(), nullable=False),
        _json("preferences"),
        sa.Column("archived", sa.Boolean(), nullable=False),
        *_stamps(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "slug", name="uq_workspace_slug"),
    )
    op.create_index(op.f("ix_workspaces_user_id"), "workspaces", ["user_id"])
    op.create_table(
        "jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=True),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("request_key", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("request", sa.Text(), nullable=False),
        _json("contract"),
        _json("route"),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("activity", sa.String(length=300), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("runner", sa.String(length=60), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_system", sa.String(length=30), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("directory", sa.Text(), nullable=False),
        sa.Column("branch", sa.String(length=200), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        _json("evidence"),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["parent_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "request_key", name="uq_job_request_key"),
    )
    for column in (
        "user_id",
        "conversation_id",
        "workspace_id",
        "parent_id",
        "state",
        "external_id",
    ):
        op.create_index(op.f(f"ix_jobs_{column}"), "jobs", [column])
    op.add_column("conversations", sa.Column("workspace_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "conversations_workspace_id_fkey",
        "conversations",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_conversations_workspace_id"), "conversations", ["workspace_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_conversations_workspace_id"), table_name="conversations")
    op.drop_constraint("conversations_workspace_id_fkey", "conversations", type_="foreignkey")
    op.drop_column("conversations", "workspace_id")
    op.drop_table("jobs")
    op.drop_table("workspaces")
