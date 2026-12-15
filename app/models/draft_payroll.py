"""DRAFT persisted payroll and filing records (M16.01-M16.04, M17.02-M17.04).

Append-only where the gate needs history: rates are effective-dated rows, run
lines and audit events are never edited, a correction is a new run.
"""

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func

from app.database import Base


class DraftEmployee(Base):
    __tablename__ = "draft_employees"
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    active = Column(Boolean, nullable=False, default=True)


class DraftPayRate(Base):
    __tablename__ = "draft_pay_rates"
    __table_args__ = (UniqueConstraint("employee_id", "effective_date", name="uq_draft_pay_rate_date"),)
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("draft_employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    effective_date = Column(Date, nullable=False)
    hourly_rate = Column(Numeric(15, 2), nullable=False)


class DraftPayrollRun(Base):
    __tablename__ = "draft_payroll_runs"
    id = Column(Integer, primary_key=True)
    run_key = Column(String(64), nullable=False, unique=True)
    status = Column(String(16), nullable=False, default="draft")  # draft, approved, paid, superseded
    preparer = Column(String(100), nullable=False)
    approved_by = Column(String(100), nullable=True)
    corrects_run_id = Column(Integer, ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DraftPayrollLine(Base):
    __tablename__ = "draft_payroll_lines"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("draft_employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    period_start = Column(Date, nullable=False)
    gross = Column(Numeric(15, 2), nullable=False)
    withholding = Column(Numeric(15, 2), nullable=False)
    employer_tax = Column(Numeric(15, 2), nullable=False)
    deductions = Column(Numeric(15, 2), nullable=False)
    net = Column(Numeric(15, 2), nullable=False)
    reversal = Column(Boolean, nullable=False, default=False)


class DraftPayrollAudit(Base):
    __tablename__ = "draft_payroll_audit"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=False, index=True)
    event = Column(String(32), nullable=False)
    actor = Column(String(100), nullable=False)
    detail = Column(Text, nullable=True)
    at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DraftFilingRecord(Base):
    __tablename__ = "draft_filing_records"
    id = Column(Integer, primary_key=True)
    jurisdiction = Column(String(64), nullable=False, index=True)
    period = Column(String(16), nullable=False)
    amount = Column(Numeric(15, 2), nullable=False)
    rule_version = Column(String(32), nullable=False)
    filed_on = Column(Date, nullable=False)
    replaces_id = Column(Integer, ForeignKey("draft_filing_records.id", ondelete="RESTRICT"), nullable=True)


class DraftLedgerLink(Base):
    """A journal entry posted for a run or filing. spec is the line list as posted (JSON),
    so a reversal can invert exactly what was posted."""

    __tablename__ = "draft_ledger_links"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("draft_payroll_runs.id", ondelete="RESTRICT"), nullable=True, index=True)
    filing_id = Column(Integer, ForeignKey("draft_filing_records.id", ondelete="RESTRICT"), nullable=True, index=True)
    transaction_id = Column(Integer, ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=False, index=True)
    kind = Column(String(16), nullable=False)  # post, pay, reverse_post, reverse_pay, remit
    spec = Column(Text, nullable=False)


class DraftDeduction(Base):
    """A standing employee-paid benefit or deduction (for example a health premium), effective-dated.
    A later row with the same name and a later date supersedes the earlier one; amount 0 stops it."""

    __tablename__ = "draft_deductions"
    __table_args__ = (UniqueConstraint("employee_id", "name", "effective_date", name="uq_draft_deduction_date"),)
    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("draft_employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    amount = Column(Numeric(15, 2), nullable=False)
    effective_date = Column(Date, nullable=False)
