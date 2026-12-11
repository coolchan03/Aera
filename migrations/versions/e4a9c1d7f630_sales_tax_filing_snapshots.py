"""Persist sales-tax filing package snapshots and approvals.

Revision ID: e4a9c1d7f630
Revises: d81f4c2a9b30
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e4a9c1d7f630"
down_revision: Union[str, None] = "d81f4c2a9b30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "sales_tax_filings" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "sales_tax_filings",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("start_date", sa.Date(), nullable=False),
            sa.Column("end_date", sa.Date(), nullable=False),
            sa.Column("company_name", sa.String(length=200), nullable=False, server_default=""),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("digest", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
            sa.Column("approved_by", sa.String(length=100), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_sales_tax_filings_id", "sales_tax_filings", ["id"])
        op.create_index("ix_sales_tax_filings_digest", "sales_tax_filings", ["digest"])


def downgrade() -> None:
    if "sales_tax_filings" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_index("ix_sales_tax_filings_digest", table_name="sales_tax_filings")
        op.drop_index("ix_sales_tax_filings_id", table_name="sales_tax_filings")
        op.drop_table("sales_tax_filings")
