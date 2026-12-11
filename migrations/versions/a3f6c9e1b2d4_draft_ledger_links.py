"""DRAFT ledger links for payroll runs and filings. Guarded create.

Revision ID: a3f6c9e1b2d4
Revises: 5e8a1c3d7f90
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a3f6c9e1b2d4"
down_revision: Union[str, None] = "5e8a1c3d7f90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "draft_ledger_links" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "draft_ledger_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("filing_id", sa.Integer(), sa.ForeignKey("draft_filing_records.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("transaction_id", sa.Integer(), sa.ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("spec", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("draft_ledger_links")
