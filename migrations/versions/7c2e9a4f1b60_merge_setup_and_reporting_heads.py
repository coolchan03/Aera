"""Merge the setup and reporting migration lanes.

Revision ID: 7c2e9a4f1b60
Revises: 6a1f3c8e2d4b, b4d8e2a1c9f3
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op

revision: str = "7c2e9a4f1b60"
down_revision: Union[str, Sequence[str], None] = (
    "6a1f3c8e2d4b",
    "b4d8e2a1c9f3",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
