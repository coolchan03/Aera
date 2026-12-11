"""Preserve each credit memo line's taxability for historical filing reports.

Revision ID: c4f1a8d2e6b0
Revises: 7c2e9a4f1b60
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4f1a8d2e6b0"
down_revision: Union[str, None] = "7c2e9a4f1b60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("credit_memo_lines")}
    if "is_taxable" not in columns:
        with op.batch_alter_table("credit_memo_lines") as batch:
            batch.add_column(
                sa.Column("is_taxable", sa.Boolean(), nullable=False, server_default=sa.true())
            )
        # Best available historical reconstruction for existing rows. New
        # memos store the decision itself, including a user override.
        op.execute(
            "UPDATE credit_memo_lines SET is_taxable = COALESCE("
            "(SELECT items.is_taxable FROM items "
            "WHERE items.id = credit_memo_lines.item_id), 1)"
        )


def downgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("credit_memo_lines")}
    if "is_taxable" in columns:
        with op.batch_alter_table("credit_memo_lines") as batch:
            batch.drop_column("is_taxable")
