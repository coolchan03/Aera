"""Freeze each payroll stub's state income-tax jurisdiction.

Revision ID: d81f4c2a9b30
Revises: c4f1a8d2e6b0
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d81f4c2a9b30"
down_revision: Union[str, None] = "c4f1a8d2e6b0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("pay_stubs")}
    if "withholding_state" not in columns:
        with op.batch_alter_table("pay_stubs") as batch:
            batch.add_column(sa.Column("withholding_state", sa.String(length=2), nullable=True))


def downgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("pay_stubs")}
    if "withholding_state" in columns:
        with op.batch_alter_table("pay_stubs") as batch:
            batch.drop_column("withholding_state")
