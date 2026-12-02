"""Add nonposting saved loan planning profiles and immutable statement checks.

Revision ID: a84c5d62f9a7
Revises: a83c4d51f8e6
"""
import sqlalchemy as sa
from alembic import op

revision = "a84c5d62f9a7"
down_revision = "a83c4d51f8e6"
branch_labels = None
depends_on = None


def upgrade():
    present = set(sa.inspect(op.get_bind()).get_table_names())
    if "loan_plan_profiles" not in present:
        op.create_table("loan_plan_profiles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("record_id", sa.String(36), unique=True, nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("active_account_id", sa.Integer(), unique=True, nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("revision >= 1", name="ck_loan_plan_revision"),
            sa.CheckConstraint("active OR active_account_id IS NULL", name="ck_loan_plan_active_claim"))
    if "loan_plan_revisions" not in present:
        op.create_table("loan_plan_revisions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("profile_id", sa.Integer(), sa.ForeignKey("loan_plan_profiles.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("snapshot", sa.Text(), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("created_by", sa.String(200), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("profile_id", "revision", name="uq_loan_plan_revision"),
            sa.CheckConstraint("revision >= 1", name="ck_loan_plan_history_revision"))
        op.create_index("ix_loan_plan_revisions_profile_id", "loan_plan_revisions", ["profile_id"])
    if "loan_statement_checks" not in present:
        op.create_table("loan_statement_checks",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("record_id", sa.String(36), unique=True, nullable=False),
            sa.Column("profile_id", sa.Integer(), nullable=False),
            sa.Column("profile_revision", sa.Integer(), nullable=False),
            sa.Column("statement_date", sa.Date(), nullable=False),
            sa.Column("lender_cents", sa.BigInteger(), nullable=False),
            sa.Column("ledger_cents", sa.BigInteger(), nullable=False),
            sa.Column("line_count", sa.BigInteger(), nullable=False),
            sa.Column("reference", sa.String(250), nullable=False),
            sa.Column("note", sa.Text(), nullable=False),
            sa.Column("created_by", sa.String(200), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["profile_id", "profile_revision"],
                ["loan_plan_revisions.profile_id", "loan_plan_revisions.revision"],
                name="fk_loan_check_revision", ondelete="RESTRICT"),
            sa.CheckConstraint("lender_cents >= 0 AND lender_cents <= 999999999999999", name="ck_loan_check_lender"),
            sa.CheckConstraint("line_count >= 0", name="ck_loan_check_line_count"))
        op.create_index("ix_loan_statement_checks_profile_id", "loan_statement_checks", ["profile_id"])


def downgrade():
    conn = op.get_bind()
    tables = ("loan_statement_checks", "loan_plan_revisions", "loan_plan_profiles")
    present = set(sa.inspect(conn).get_table_names())
    for table in tables:
        if table in present and conn.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one():
            raise RuntimeError("Saved loan planning evidence exists. Restore the pre-migration backup instead.")
    for table in tables:
        if table in present:
            op.drop_table(table)
