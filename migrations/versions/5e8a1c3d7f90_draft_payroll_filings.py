"""DRAFT payroll and filing records (M16, M17.02-M17.04). Guarded create.

Revision ID: 5e8a1c3d7f90
Revises: 9d2f4b6a8c10
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "5e8a1c3d7f90"
down_revision: Union[str, None] = "9d2f4b6a8c10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "draft_employees" not in existing:
        op.create_table(
            "draft_employees",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        )
    if "draft_pay_rates" not in existing:
        op.create_table(
            "draft_pay_rates",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("draft_employees.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("effective_date", sa.Date(), nullable=False),
            sa.Column("hourly_rate", sa.Numeric(15, 2), nullable=False),
            sa.UniqueConstraint("employee_id", "effective_date", name="uq_draft_pay_rate_date"),
        )
    if "draft_payroll_runs" not in existing:
        op.create_table(
            "draft_payroll_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("run_key", sa.String(64), nullable=False, unique=True),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("preparer", sa.String(100), nullable=False),
            sa.Column("approved_by", sa.String(100), nullable=True),
            sa.Column("corrects_run_id", sa.Integer(), sa.ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    if "draft_payroll_lines" not in existing:
        op.create_table(
            "draft_payroll_lines",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("draft_employees.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("period_start", sa.Date(), nullable=False),
            sa.Column("gross", sa.Numeric(15, 2), nullable=False),
            sa.Column("withholding", sa.Numeric(15, 2), nullable=False),
            sa.Column("employer_tax", sa.Numeric(15, 2), nullable=False),
            sa.Column("deductions", sa.Numeric(15, 2), nullable=False),
            sa.Column("net", sa.Numeric(15, 2), nullable=False),
            sa.Column("reversal", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    if "draft_payroll_audit" not in existing:
        op.create_table(
            "draft_payroll_audit",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("event", sa.String(32), nullable=False),
            sa.Column("actor", sa.String(100), nullable=False),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    if "draft_filing_records" not in existing:
        op.create_table(
            "draft_filing_records",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("jurisdiction", sa.String(64), nullable=False),
            sa.Column("period", sa.String(16), nullable=False),
            sa.Column("amount", sa.Numeric(15, 2), nullable=False),
            sa.Column("rule_version", sa.String(32), nullable=False),
            sa.Column("filed_on", sa.Date(), nullable=False),
            sa.Column("replaces_id", sa.Integer(), sa.ForeignKey("draft_filing_records.id", ondelete="RESTRICT"), nullable=True),
        )


def downgrade() -> None:
    for t in ("draft_filing_records", "draft_payroll_audit", "draft_payroll_lines", "draft_payroll_runs", "draft_pay_rates", "draft_employees"):
        op.drop_table(t)
