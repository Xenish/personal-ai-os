"""Introduce first-class artifact metadata and storage indirection.

Revision ID: 0005_artifact_service_v1
Revises: 0004_active_attempt_unique_index
Create Date: 2026-07-14 08:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005_artifact_service_v1"
down_revision: str | None = "0004_active_attempt_unique_index"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

artifact_role = postgresql.ENUM("input", "output", name="artifact_role", create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    artifact_role.create(bind, checkfirst=True)

    op.add_column(
        "job_artifacts",
        sa.Column("role", artifact_role, nullable=True),
    )
    op.add_column(
        "job_artifacts",
        sa.Column("logical_path", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "job_artifacts",
        sa.Column("storage_key", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "job_artifacts",
        sa.Column("content_type", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "job_artifacts",
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "job_artifacts",
        sa.Column("sha256", sa.String(length=64), nullable=True),
    )

    op.execute("UPDATE job_artifacts SET metadata_json = '{}'::jsonb WHERE metadata_json IS NULL")
    op.execute("DELETE FROM job_artifacts")

    op.drop_column("job_artifacts", "artifact_type")
    op.drop_column("job_artifacts", "uri")

    op.alter_column("job_artifacts", "role", nullable=False)
    op.alter_column("job_artifacts", "logical_path", nullable=False)
    op.alter_column("job_artifacts", "storage_key", nullable=False)
    op.alter_column("job_artifacts", "content_type", nullable=False)
    op.alter_column("job_artifacts", "size_bytes", nullable=False)
    op.alter_column("job_artifacts", "sha256", nullable=False)

    op.create_index(op.f("ix_job_artifacts_role"), "job_artifacts", ["role"], unique=False)
    op.create_index("uq_job_artifacts_storage_key", "job_artifacts", ["storage_key"], unique=True)
    op.create_index(
        "uq_job_artifacts_input_job_path",
        "job_artifacts",
        ["job_id", "logical_path"],
        unique=True,
        postgresql_where=sa.text("role = 'input'"),
    )
    op.create_index(
        "uq_job_artifacts_output_attempt_path",
        "job_artifacts",
        ["attempt_id", "logical_path"],
        unique=True,
        postgresql_where=sa.text("role = 'output'"),
    )


def downgrade() -> None:
    op.drop_index("uq_job_artifacts_output_attempt_path", table_name="job_artifacts")
    op.drop_index("uq_job_artifacts_input_job_path", table_name="job_artifacts")
    op.drop_index("uq_job_artifacts_storage_key", table_name="job_artifacts")
    op.drop_index(op.f("ix_job_artifacts_role"), table_name="job_artifacts")

    op.add_column(
        "job_artifacts",
        sa.Column("uri", sa.String(length=1024), nullable=True),
    )
    op.add_column(
        "job_artifacts",
        sa.Column("artifact_type", sa.String(length=100), nullable=True),
    )

    op.execute("DELETE FROM job_artifacts")

    op.drop_column("job_artifacts", "sha256")
    op.drop_column("job_artifacts", "size_bytes")
    op.drop_column("job_artifacts", "content_type")
    op.drop_column("job_artifacts", "storage_key")
    op.drop_column("job_artifacts", "logical_path")
    op.drop_column("job_artifacts", "role")

    op.alter_column("job_artifacts", "uri", nullable=False)
    op.alter_column("job_artifacts", "artifact_type", nullable=False)

    bind = op.get_bind()
    artifact_role.drop(bind, checkfirst=True)
