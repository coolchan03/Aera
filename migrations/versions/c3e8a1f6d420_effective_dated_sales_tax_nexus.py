"""Preserve jurisdiction nexus status by effective date.

Revision ID: c3e8a1f6d420
Revises: b8d1e5a2c640
Create Date: 2026-12-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3e8a1f6d420"
down_revision: Union[str, None] = "b8d1e5a2c640"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "sales_tax_nexus_periods" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "sales_tax_nexus_periods",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("location_id", sa.Integer(), nullable=False),
            sa.Column("nexus_registered", sa.Boolean(), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("source", sa.String(length=500), nullable=True),
            sa.Column("created_by", sa.String(length=100), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["location_id"], ["sales_tax_locations.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("location_id", "effective_from", name="uq_sales_tax_nexus_location_start"),
        )
        op.create_index("ix_sales_tax_nexus_periods_id", "sales_tax_nexus_periods", ["id"])
        op.create_index("ix_sales_tax_nexus_periods_location_id", "sales_tax_nexus_periods", ["location_id"])


def downgrade() -> None:
    if "sales_tax_nexus_periods" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_index("ix_sales_tax_nexus_periods_location_id", table_name="sales_tax_nexus_periods")
        op.drop_index("ix_sales_tax_nexus_periods_id", table_name="sales_tax_nexus_periods")
        op.drop_table("sales_tax_nexus_periods")
