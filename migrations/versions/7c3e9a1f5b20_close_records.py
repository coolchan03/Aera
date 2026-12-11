"""close records: checklist ticks, workpapers and notes, dimension history (M09.03)

Append-only tables. Guarded so a database whose create_all already made the
tables is left as it is. Runs on SQLite and PostgreSQL.

Revision ID: 7c3e9a1f5b20
Revises: 3a4b5c6d7e8f
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "7c3e9a1f5b20"
down_revision: Union[str, None] = "3a4b5c6d7e8f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    existing = set(insp.get_table_names())

    if "closing_checklist_events" not in existing:
        op.create_table(
            "closing_checklist_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("period_end", sa.Date(), nullable=False),
            sa.Column("activity", sa.String(length=64), nullable=False),
            sa.Column("action", sa.String(length=8), nullable=False),
            sa.Column("actor", sa.String(length=100), nullable=False),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("action IN ('tick', 'untick')", name="ck_closing_event_action"),
        )
        op.create_index("ix_closing_checklist_events_period_end", "closing_checklist_events", ["period_end"])

    if "workpapers" not in existing:
        op.create_table(
            "workpapers",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("period_end", sa.Date(), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("created_by", sa.String(length=100), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_workpapers_period_end", "workpapers", ["period_end"])

    if "workpaper_notes" not in existing:
        op.create_table(
            "workpaper_notes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "workpaper_id",
                sa.Integer(),
                sa.ForeignKey("workpapers.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("author", sa.String(length=100), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_workpaper_notes_workpaper_id", "workpaper_notes", ["workpaper_id"])

    if "dimension_assignment_history" not in existing:
        op.create_table(
            "dimension_assignment_history",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "transaction_line_id",
                sa.Integer(),
                sa.ForeignKey("transaction_lines.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("dimension", sa.String(length=16), nullable=False),
            sa.Column("value_id", sa.Integer(), nullable=True),
            sa.Column("effective_date", sa.Date(), nullable=False),
            sa.Column("changed_by", sa.String(length=100), nullable=False),
            sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("dimension IN ('class', 'job')", name="ck_dimension_history_kind"),
        )
        op.create_index(
            "ix_dimension_assignment_history_transaction_line_id",
            "dimension_assignment_history",
            ["transaction_line_id"],
        )


def downgrade() -> None:
    op.drop_table("dimension_assignment_history")
    op.drop_table("workpaper_notes")
    op.drop_table("workpapers")
    op.drop_table("closing_checklist_events")
