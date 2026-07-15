"""Add operator control API v1 worker pairing and policy fields.

Revision ID: 0007_operator_control_api_v1
Revises: 0006_python_script_job_v1
Create Date: 2026-07-15 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_operator_control_api_v1"
down_revision: str | None = "0006_python_script_job_v1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


worker_pairing_state_enum = postgresql.ENUM(
    "pending",
    "approved",
    "rejected",
    "expired",
    name="worker_pairing_state",
    create_type=False,
)


def upgrade() -> None:
    worker_pairing_state_enum.create(op.get_bind(), checkfirst=True)

    op.add_column(
        "workers",
        sa.Column("approved_capabilities", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("workers", sa.Column("agent_version", sa.String(length=100), nullable=True))
    op.execute("UPDATE workers SET approved_capabilities = capabilities")
    op.alter_column("workers", "approved_capabilities", nullable=False)

    op.create_table(
        "worker_pairings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("worker_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("state", worker_pairing_state_enum, nullable=False),
        sa.Column("pairing_code_hash", sa.String(length=255), nullable=False),
        sa.Column("pairing_code_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bootstrap_secret_hash", sa.String(length=255), nullable=True),
        sa.Column("bootstrap_secret_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("display_name_requested", sa.String(length=255), nullable=True),
        sa.Column("public_key_requested", sa.Text(), nullable=True),
        sa.Column(
            "reported_capabilities",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("agent_version", sa.String(length=100), nullable=True),
        sa.Column(
            "status_poll_failed_attempt_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("credential_issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("credential_delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["worker_id"], ["workers.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("pairing_code_hash"),
    )
    op.create_index("ix_worker_pairings_worker_id", "worker_pairings", ["worker_id"])
    op.create_index("ix_worker_pairings_state", "worker_pairings", ["state"])


def downgrade() -> None:
    op.drop_index("ix_worker_pairings_state", table_name="worker_pairings")
    op.drop_index("ix_worker_pairings_worker_id", table_name="worker_pairings")
    op.drop_table("worker_pairings")
    op.drop_column("workers", "agent_version")
    op.drop_column("workers", "approved_capabilities")
    worker_pairing_state_enum.drop(op.get_bind(), checkfirst=True)
