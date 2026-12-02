"""Explicit book-depreciable classification on the existing asset type.

Revision ID: a85d6e73f0b8
Revises: a84c5d62f9a7
"""
import sqlalchemy as sa
from alembic import op

revision = "a85d6e73f0b8"
down_revision = "a84c5d62f9a7"
branch_labels = None
depends_on = None


def upgrade():
    if "book_depreciable" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("fixed_asset_types")}:
        op.add_column("fixed_asset_types", sa.Column("book_depreciable", sa.Boolean(),
                      nullable=False, server_default=sa.true()))


def downgrade():
    conn = op.get_bind()
    if "book_depreciable" not in {c["name"] for c in sa.inspect(conn).get_columns("fixed_asset_types")}:
        return
    if conn.execute(sa.text("SELECT COUNT(*) FROM fixed_asset_types WHERE NOT book_depreciable")).scalar_one():
        raise RuntimeError("Nondepreciable asset types exist. Restore the pre-migration backup instead.")
    op.drop_column("fixed_asset_types", "book_depreciable")
