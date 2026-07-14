"""Initial scaffold migration.

Revision ID: 0001_initial_scaffold
Revises:
Create Date: 2026-07-14 00:00:00
"""

from collections.abc import Sequence

revision: str = "0001_initial_scaffold"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
