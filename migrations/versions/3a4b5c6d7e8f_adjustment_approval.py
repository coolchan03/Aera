"""adjusting entry approval (2.7)

A journal entry marked as an adjusting entry gets two columns: who approved
it and when. Both stay empty until a sign-in other than the poster approves
it. Guarded so a database whose create_all already made the columns is
left as it is. Runs on SQLite and PostgreSQL.

Revision ID: 3a4b5c6d7e8f
Revises: a85d6e73f0b8
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "3a4b5c6d7e8f"
down_revision: Union[str, None] = "a85d6e73f0b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "transactions" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("transactions")}
    if "adjustment_approved_by" not in cols:
        op.add_column(
            "transactions",
            sa.Column("adjustment_approved_by", sa.String(length=100), nullable=True),
        )
    if "adjustment_approved_at" not in cols:
        op.add_column(
            "transactions",
            sa.Column("adjustment_approved_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "transactions" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("transactions")}
    if "adjustment_approved_at" in cols:
        op.drop_column("transactions", "adjustment_approved_at")
    if "adjustment_approved_by" in cols:
        op.drop_column("transactions", "adjustment_approved_by")
