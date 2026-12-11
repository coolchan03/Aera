"""Prepaid and accrual schedules (M09.04).

A schedule spreads a total evenly over whole months from its start period.
Each posting is one run for one month; a run is unique per schedule and
period, so a repeated run cannot post twice. Every change to the terms is a
revision row, so the history of terms stays readable.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    true,
)

from app.database import Base


class AmortSchedule(Base):
    __tablename__ = "amort_schedules"
    __table_args__ = (
        CheckConstraint("kind IN ('prepaid', 'accrual')", name="ck_amort_schedule_kind"),
        CheckConstraint("months >= 1", name="ck_amort_schedule_months"),
        CheckConstraint("revision >= 1", name="ck_amort_schedule_revision"),
    )
    id = Column(Integer, primary_key=True)
    kind = Column(String(16), nullable=False)
    name = Column(String(200), nullable=False)
    # prepaid: the asset being used up; accrual: the liability being settled.
    balance_account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    expense_account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    # current terms
    total = Column(Numeric(15, 2), nullable=False)
    months = Column(Integer, nullable=False)
    start_period = Column(Date, nullable=False)  # first day of the first month
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    active = Column(Boolean, nullable=False, default=True, server_default=true())
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AmortScheduleRevision(Base):
    __tablename__ = "amort_schedule_revisions"
    __table_args__ = (
        UniqueConstraint("schedule_id", "revision", name="uq_amort_schedule_revision"),
    )
    id = Column(Integer, primary_key=True)
    schedule_id = Column(Integer, ForeignKey("amort_schedules.id", ondelete="RESTRICT"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    total = Column(Numeric(15, 2), nullable=False)
    months = Column(Integer, nullable=False)
    start_period = Column(Date, nullable=False)
    recorded_by = Column(String(100), nullable=False)
    recorded_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AmortScheduleRun(Base):
    __tablename__ = "amort_schedule_runs"
    __table_args__ = (
        # one posting per schedule per month, however often a run is asked for
        UniqueConstraint("schedule_id", "period", name="uq_amort_schedule_run_period"),
    )
    id = Column(Integer, primary_key=True)
    schedule_id = Column(Integer, ForeignKey("amort_schedules.id", ondelete="RESTRICT"), nullable=False, index=True)
    period = Column(Date, nullable=False)  # first day of the month posted
    revision = Column(Integer, nullable=False)  # terms in force when posted
    amount = Column(Numeric(15, 2), nullable=False)
    transaction_id = Column(Integer, ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
