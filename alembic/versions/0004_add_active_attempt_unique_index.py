"""Add active attempt uniqueness safeguard.

Revision ID: 0004_active_attempt_unique_index
Revises: 0003_attempt_assigned
Create Date: 2026-07-14 03:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_active_attempt_unique_index"
down_revision: str | None = "0003_attempt_assigned"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_job_attempts_active_job",
        "job_attempts",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('assigned', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("uq_job_attempts_active_job", table_name="job_attempts")
