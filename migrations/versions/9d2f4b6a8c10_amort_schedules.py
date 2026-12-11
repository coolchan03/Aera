"""prepaid and accrual schedules: terms, revisions and runs (M09.04)

Guarded so a database whose create_all already made the tables is left as
it is. Runs on SQLite and PostgreSQL.

Revision ID: 9d2f4b6a8c10
Revises: 7c3e9a1f5b20
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "9d2f4b6a8c10"
down_revision: Union[str, None] = "7c3e9a1f5b20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    existing = set(insp.get_table_names())

    if "amort_schedules" not in existing:
        op.create_table(
            "amort_schedules",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("balance_account_id", sa.Integer(), sa.ForeignKey("accounts.id"), nullable=False),
            sa.Column("expense_account_id", sa.Integer(), sa.ForeignKey("accounts.id"), nullable=False),
            sa.Column("total", sa.Numeric(15, 2), nullable=False),
            sa.Column("months", sa.Integer(), nullable=False),
            sa.Column("start_period", sa.Date(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("kind IN ('prepaid', 'accrual')", name="ck_amort_schedule_kind"),
            sa.CheckConstraint("months >= 1", name="ck_amort_schedule_months"),
            sa.CheckConstraint("revision >= 1", name="ck_amort_schedule_revision"),
        )

    if "amort_schedule_revisions" not in existing:
        op.create_table(
            "amort_schedule_revisions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "schedule_id",
                sa.Integer(),
                sa.ForeignKey("amort_schedules.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("total", sa.Numeric(15, 2), nullable=False),
            sa.Column("months", sa.Integer(), nullable=False),
            sa.Column("start_period", sa.Date(), nullable=False),
            sa.Column("recorded_by", sa.String(length=100), nullable=False),
            sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("schedule_id", "revision", name="uq_amort_schedule_revision"),
        )
        op.create_index("ix_amort_schedule_revisions_schedule_id", "amort_schedule_revisions", ["schedule_id"])

    if "amort_schedule_runs" not in existing:
        op.create_table(
            "amort_schedule_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "schedule_id",
                sa.Integer(),
                sa.ForeignKey("amort_schedules.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("period", sa.Date(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("amount", sa.Numeric(15, 2), nullable=False),
            sa.Column(
                "transaction_id",
                sa.Integer(),
                sa.ForeignKey("transactions.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("schedule_id", "period", name="uq_amort_schedule_run_period"),
        )
        op.create_index("ix_amort_schedule_runs_schedule_id", "amort_schedule_runs", ["schedule_id"])


def downgrade() -> None:
    op.drop_table("amort_schedule_runs")
    op.drop_table("amort_schedule_revisions")
    op.drop_table("amort_schedules")
