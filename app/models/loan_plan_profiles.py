"""Company-local planning metadata. No loan balance is authoritative here.

The immutable revision and statement-check rows preserve the exact inputs and
observed GL balance, without creating a posting, reservation or second ledger.
"""
from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey,
    ForeignKeyConstraint, Integer, String, Text, UniqueConstraint, func, true,
)

from app.database import Base


class LoanPlanProfile(Base):
    __tablename__ = "loan_plan_profiles"
    __table_args__ = (
        CheckConstraint("revision >= 1", name="ck_loan_plan_revision"),
        CheckConstraint("active OR active_account_id IS NULL", name="ck_loan_plan_active_claim"),
    )
    id = Column(Integer, primary_key=True)
    record_id = Column(String(36), unique=True, nullable=False)
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    active = Column(Boolean, nullable=False, default=True, server_default=true())
    # Only one live profile may claim a dedicated liability account. It is
    # intentionally not an FK: optional planning must not block chart changes.
    active_account_id = Column(Integer, unique=True, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LoanPlanRevision(Base):
    __tablename__ = "loan_plan_revisions"
    __table_args__ = (
        UniqueConstraint("profile_id", "revision", name="uq_loan_plan_revision"),
        CheckConstraint("revision >= 1", name="ck_loan_plan_history_revision"),
    )
    id = Column(Integer, primary_key=True)
    profile_id = Column(Integer, ForeignKey("loan_plan_profiles.id", ondelete="RESTRICT"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    # Canonical JSON TEXT preserves every decimal as a string on both engines.
    snapshot = Column(Text, nullable=False)
    reason = Column(Text, nullable=False)
    created_by = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LoanStatementCheck(Base):
    __tablename__ = "loan_statement_checks"
    __table_args__ = (
        ForeignKeyConstraint(["profile_id", "profile_revision"],
            ["loan_plan_revisions.profile_id", "loan_plan_revisions.revision"],
            name="fk_loan_check_revision", ondelete="RESTRICT"),
        CheckConstraint("lender_cents >= 0 AND lender_cents <= 999999999999999", name="ck_loan_check_lender"),
        CheckConstraint("line_count >= 0", name="ck_loan_check_line_count"),
    )
    id = Column(Integer, primary_key=True)
    record_id = Column(String(36), unique=True, nullable=False)
    profile_id = Column(Integer, nullable=False, index=True)
    profile_revision = Column(Integer, nullable=False)
    statement_date = Column(Date, nullable=False)
    lender_cents = Column(BigInteger, nullable=False)
    ledger_cents = Column(BigInteger, nullable=False)
    line_count = Column(BigInteger, nullable=False)
    reference = Column(String(250), nullable=False)
    note = Column(Text, nullable=False)
    created_by = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
