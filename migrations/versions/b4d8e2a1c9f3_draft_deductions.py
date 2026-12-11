"""draft standing deductions and benefits, effective-dated (M16.01)

Guarded so a database whose create_all already made the table is left as it is.

Revision ID: b4d8e2a1c9f3
Revises: a3f6c9e1b2d4
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b4d8e2a1c9f3"
down_revision: Union[str, None] = "a3f6c9e1b2d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "draft_deductions" not in set(insp.get_table_names()):
        op.create_table(
            "draft_deductions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("draft_employees.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("amount", sa.Numeric(15, 2), nullable=False),
            sa.Column("effective_date", sa.Date(), nullable=False),
            sa.UniqueConstraint("employee_id", "name", "effective_date", name="uq_draft_deduction_date"),
        )
        op.create_index("ix_draft_deductions_employee_id", "draft_deductions", ["employee_id"])


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "draft_deductions" in set(insp.get_table_names()):
        op.drop_index("ix_draft_deductions_employee_id", table_name="draft_deductions")
        op.drop_table("draft_deductions")
