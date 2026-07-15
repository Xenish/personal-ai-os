"""Add python script job execution profile and artifact upload idempotency.

Revision ID: 0006_python_script_job_v1
Revises: 0005_artifact_service_v1
Create Date: 2026-07-14 11:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_python_script_job_v1"
down_revision: str | None = "0005_artifact_service_v1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("execution_profile", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "job_artifacts",
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
    )
    op.create_index(
        "uq_job_artifacts_output_attempt_idempotency_key",
        "job_artifacts",
        ["attempt_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("role = 'output' AND idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_job_artifacts_output_attempt_idempotency_key", table_name="job_artifacts")
    op.drop_column("job_artifacts", "idempotency_key")
    op.drop_column("jobs", "execution_profile")
