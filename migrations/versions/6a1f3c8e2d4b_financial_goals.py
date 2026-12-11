"""financial goals (M12.06)

Profitability, minimum-balance and ROI goals with an entity, a period, a
baseline and a target. New table only.

Revision ID: 6a1f3c8e2d4b
Revises: 5e0a7c3d9b1f
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "6a1f3c8e2d4b"
down_revision: Union[str, None] = "5e0a7c3d9b1f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "financial_goals" in insp.get_table_names():
        return
    op.create_table(
        "financial_goals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("goal_type", sa.String(20), nullable=False),
        sa.Column("entity", sa.String(200), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("baseline", sa.Numeric(15, 2), nullable=False),
        sa.Column("target", sa.Numeric(15, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_financial_goals_id", "financial_goals", ["id"])
    op.create_index("ix_financial_goals_goal_type", "financial_goals", ["goal_type"])


def downgrade() -> None:
    op.drop_index("ix_financial_goals_goal_type", table_name="financial_goals")
    op.drop_index("ix_financial_goals_id", table_name="financial_goals")
    op.drop_table("financial_goals")
