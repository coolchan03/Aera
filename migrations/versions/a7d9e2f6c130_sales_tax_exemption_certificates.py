"""Store approved customer sales-tax exemption certificates.

Revision ID: a7d9e2f6c130
Revises: f3c7a1d9e520
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7d9e2f6c130"
down_revision: Union[str, None] = "f3c7a1d9e520"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "sales_tax_exemption_certificates" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "sales_tax_exemption_certificates",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("customer_id", sa.Integer(), nullable=False),
            sa.Column("location_id", sa.Integer(), nullable=False),
            sa.Column("certificate_number", sa.String(length=100), nullable=False),
            sa.Column("valid_from", sa.Date(), nullable=False),
            sa.Column("valid_to", sa.Date(), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
            sa.Column("approved_by", sa.String(length=100), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_on", sa.Date(), nullable=True),
            sa.Column("revoked_by", sa.String(length=100), nullable=True),
            sa.Column("revocation_note", sa.String(length=300), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["location_id"], ["sales_tax_locations.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_sales_tax_exemption_certificates_id", "sales_tax_exemption_certificates", ["id"])
        op.create_index("ix_sales_tax_exemption_certificates_customer_id", "sales_tax_exemption_certificates", ["customer_id"])
        op.create_index("ix_sales_tax_exemption_certificates_location_id", "sales_tax_exemption_certificates", ["location_id"])


def downgrade() -> None:
    if "sales_tax_exemption_certificates" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_index("ix_sales_tax_exemption_certificates_location_id", table_name="sales_tax_exemption_certificates")
        op.drop_index("ix_sales_tax_exemption_certificates_customer_id", table_name="sales_tax_exemption_certificates")
        op.drop_index("ix_sales_tax_exemption_certificates_id", table_name="sales_tax_exemption_certificates")
        op.drop_table("sales_tax_exemption_certificates")
