"""Rename job attempt leased state to assigned.

Revision ID: 0003_attempt_assigned
Revises: 0002_add_worker_and_job_tables
Create Date: 2026-07-14 02:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_attempt_assigned"
down_revision: str | None = "0002_add_worker_and_job_tables"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE job_attempt_state RENAME VALUE 'leased' TO 'assigned'")


def downgrade() -> None:
    op.execute("ALTER TYPE job_attempt_state RENAME VALUE 'assigned' TO 'leased'")
