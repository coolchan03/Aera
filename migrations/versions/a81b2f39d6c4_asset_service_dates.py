"""Record the depreciation start separately from the asset purchase date.

Revision ID: a81b2f39d6c4
Revises: c1128e5a7d0f
"""

import sqlalchemy as sa
from alembic import op

revision = "a81b2f39d6c4"
down_revision = "c1128e5a7d0f"
branch_labels = None
depends_on = None

TABLE = "fixed_assets"
FIELD = "placed_in_service_date"
CHECK = "ck_asset_service_after_purchase"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    column = next((c for c in inspector.get_columns(TABLE) if c["name"] == FIELD), None)
    if column is None:
        op.add_column(TABLE, sa.Column(FIELD, sa.Date(), nullable=True))
    if column is None or column["nullable"]:
        # Only initialize the new date. Preserve opening cutoffs, totals and journals.
        op.execute(
            "UPDATE fixed_assets SET placed_in_service_date = purchase_date "
            "WHERE placed_in_service_date IS NULL"
        )
    checks = {c["name"] for c in inspector.get_check_constraints(TABLE)}
    with op.batch_alter_table(TABLE) as batch:
        if column is None or column["nullable"]:
            batch.alter_column(FIELD, existing_type=sa.Date(), nullable=False)
        if CHECK not in checks:
            batch.create_check_constraint(
                CHECK, "placed_in_service_date >= purchase_date"
            )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if FIELD not in {c["name"] for c in inspector.get_columns(TABLE)}:
        return
    with op.batch_alter_table(TABLE) as batch:
        if CHECK in {c["name"] for c in inspector.get_check_constraints(TABLE)}:
            batch.drop_constraint(CHECK, type_="check")
        batch.drop_column(FIELD)
