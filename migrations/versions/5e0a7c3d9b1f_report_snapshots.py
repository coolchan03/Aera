"""report snapshots (M12.01)

A saved report can keep snapshots: the figures its parameters produced at a
moment, with a digest, so exports reconcile to a fixed record. New table only.

Guarded so a file whose create_all already made the table is left as it is.

Revision ID: 5e0a7c3d9b1f
Revises: 3a4b5c6d7e8f
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "5e0a7c3d9b1f"
down_revision: Union[str, None] = "3a4b5c6d7e8f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "report_snapshots" in insp.get_table_names():
        return
    op.create_table(
        "report_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("saved_report_id", sa.Integer(), sa.ForeignKey("saved_reports.id"), nullable=False),
        sa.Column("report_type", sa.String(50), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_report_snapshots_id", "report_snapshots", ["id"])
    op.create_index("ix_report_snapshots_saved_report_id", "report_snapshots", ["saved_report_id"])


def downgrade() -> None:
    op.drop_index("ix_report_snapshots_saved_report_id", table_name="report_snapshots")
    op.drop_index("ix_report_snapshots_id", table_name="report_snapshots")
    op.drop_table("report_snapshots")
