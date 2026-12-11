"""Persist sales-tax jurisdiction assignments and rate history.

Revision ID: f3c7a1d9e520
Revises: e4a9c1d7f630
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f3c7a1d9e520"
down_revision: Union[str, None] = "e4a9c1d7f630"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "sales_tax_locations" not in tables:
        op.create_table(
            "sales_tax_locations",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("class_id", sa.Integer(), nullable=False),
            sa.Column("jurisdiction_code", sa.String(length=120), nullable=False),
            sa.Column("state", sa.String(length=2), nullable=False),
            sa.Column("county", sa.String(length=100), nullable=True),
            sa.Column("city", sa.String(length=100), nullable=True),
            sa.Column("nexus_registered", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["class_id"], ["classes.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("class_id", name="uq_sales_tax_location_class"),
        )
        op.create_index("ix_sales_tax_locations_id", "sales_tax_locations", ["id"])
    if "sales_tax_rules" not in tables:
        op.create_table(
            "sales_tax_rules",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("location_id", sa.Integer(), nullable=False),
            sa.Column("component", sa.String(length=64), nullable=False),
            sa.Column("rate", sa.Numeric(9, 6), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("rule_version", sa.String(length=64), nullable=False),
            sa.Column("source", sa.String(length=500), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["location_id"], ["sales_tax_locations.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("location_id", "component", "effective_from", name="uq_sales_tax_rule_start"),
        )
        op.create_index("ix_sales_tax_rules_id", "sales_tax_rules", ["id"])
        op.create_index("ix_sales_tax_rules_location_id", "sales_tax_rules", ["location_id"])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "sales_tax_rules" in tables:
        op.drop_index("ix_sales_tax_rules_location_id", table_name="sales_tax_rules")
        op.drop_index("ix_sales_tax_rules_id", table_name="sales_tax_rules")
        op.drop_table("sales_tax_rules")
    if "sales_tax_locations" in tables:
        op.drop_index("ix_sales_tax_locations_id", table_name="sales_tax_locations")
        op.drop_table("sales_tax_locations")
