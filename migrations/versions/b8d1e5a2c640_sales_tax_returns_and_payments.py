"""Persist filed sales-tax returns and linked payment history.

Revision ID: b8d1e5a2c640
Revises: a7d9e2f6c130
Create Date: 2026-12-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b8d1e5a2c640"
down_revision: Union[str, None] = "a7d9e2f6c130"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "sales_tax_returns" not in tables:
        op.create_table(
            "sales_tax_returns",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("filing_id", sa.Integer(), nullable=False),
            sa.Column("location_id", sa.Integer(), nullable=False),
            sa.Column("period_start", sa.Date(), nullable=False),
            sa.Column("period_end", sa.Date(), nullable=False),
            sa.Column("jurisdiction_code", sa.String(length=120), nullable=False),
            sa.Column("taxable_sales", sa.Numeric(15, 2), nullable=False),
            sa.Column("reported_tax", sa.Numeric(15, 2), nullable=False),
            sa.Column("filed_on", sa.Date(), nullable=False),
            sa.Column("confirmation_number", sa.String(length=100), nullable=True),
            sa.Column("filed_by", sa.String(length=100), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["filing_id"], ["sales_tax_filings.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["location_id"], ["sales_tax_locations.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("filing_id", "location_id", name="uq_sales_tax_return_snapshot_location"),
        )
        op.create_index("ix_sales_tax_returns_id", "sales_tax_returns", ["id"])
        op.create_index("ix_sales_tax_returns_filing_id", "sales_tax_returns", ["filing_id"])
        op.create_index("ix_sales_tax_returns_location_id", "sales_tax_returns", ["location_id"])
    if "sales_tax_return_payments" not in tables:
        op.create_table(
            "sales_tax_return_payments",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("return_id", sa.Integer(), nullable=False),
            sa.Column("transaction_id", sa.Integer(), nullable=False),
            sa.Column("amount", sa.Numeric(15, 2), nullable=False),
            sa.Column("paid_on", sa.Date(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["return_id"], ["sales_tax_returns.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["transaction_id"], ["transactions.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("transaction_id", name="uq_sales_tax_return_payment_transaction"),
        )
        op.create_index("ix_sales_tax_return_payments_id", "sales_tax_return_payments", ["id"])
        op.create_index("ix_sales_tax_return_payments_return_id", "sales_tax_return_payments", ["return_id"])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "sales_tax_return_payments" in tables:
        op.drop_index("ix_sales_tax_return_payments_return_id", table_name="sales_tax_return_payments")
        op.drop_index("ix_sales_tax_return_payments_id", table_name="sales_tax_return_payments")
        op.drop_table("sales_tax_return_payments")
    if "sales_tax_returns" in tables:
        op.drop_index("ix_sales_tax_returns_location_id", table_name="sales_tax_returns")
        op.drop_index("ix_sales_tax_returns_filing_id", table_name="sales_tax_returns")
        op.drop_index("ix_sales_tax_returns_id", table_name="sales_tax_returns")
        op.drop_table("sales_tax_returns")
