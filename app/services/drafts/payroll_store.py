"""DRAFT persisted payroll (M16.01-M16.04): employees, effective-dated rates, runs,
approval, payment, correction with an audit log, and reconciliation across runs.

Pay math is the draft in payroll.py; this module stores its results. A correction
never edits a line: the original run's lines are kept, a reversal is recorded as
negated lines on the original run, and the corrected run is a new run.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.draft_payroll import DraftDeduction, DraftEmployee, DraftPayRate, DraftPayrollAudit, DraftPayrollLine, DraftPayrollRun
from app.services.drafts import payroll as P


def add_employee(db: Session, name: str) -> DraftEmployee:
    if not (name or "").strip():
        raise ValueError("An employee needs a name")
    emp = DraftEmployee(name=name.strip(), active=True)
    db.add(emp)
    db.flush()
    return emp


def set_rate(db: Session, employee_id: int, effective: date, hourly: Decimal) -> DraftPayRate:
    if db.get(DraftEmployee, employee_id) is None:
        raise LookupError("Employee not found")
    if Decimal(hourly) <= 0:
        raise ValueError("A rate is positive")
    if db.query(DraftPayRate).filter_by(employee_id=employee_id, effective_date=effective).first():
        raise ValueError("A rate already takes effect that day; change the rate on another date")
    row = DraftPayRate(employee_id=employee_id, effective_date=effective, hourly_rate=Decimal(hourly))
    db.add(row)
    db.flush()
    return row


def set_deduction(db: Session, employee_id: int, name: str, amount, effective: date) -> DraftDeduction:
    if db.get(DraftEmployee, employee_id) is None:
        raise LookupError("Employee not found")
    if not (name or "").strip():
        raise ValueError("A deduction needs a name")
    if Decimal(str(amount)) < 0:
        raise ValueError("A deduction is zero or positive")
    if db.query(DraftDeduction).filter_by(employee_id=employee_id, name=name.strip(), effective_date=effective).first():
        raise ValueError("That deduction already takes effect that day")
    row = DraftDeduction(employee_id=employee_id, name=name.strip(), amount=Decimal(str(amount)), effective_date=effective)
    db.add(row)
    db.flush()
    return row


def deductions_on(db: Session, employee_id: int, on: date) -> list[dict]:
    """Standing deductions in force on a date: per name, the latest row effective on or before it."""
    latest: dict[str, DraftDeduction] = {}
    for row in db.query(DraftDeduction).filter_by(employee_id=employee_id).all():
        if row.effective_date > on:
            continue
        cur = latest.get(row.name)
        if cur is None or row.effective_date > cur.effective_date:
            latest[row.name] = row
    return [{"name": r.name, "amount": str(r.amount)} for r in sorted(latest.values(), key=lambda r: r.name)
            if Decimal(r.amount) > 0]


def _employee_dict(db: Session, employee_id: int, deductions: list | None = None) -> dict:
    emp = db.get(DraftEmployee, employee_id)
    if emp is None:
        raise LookupError("Employee not found")
    rates = db.query(DraftPayRate).filter_by(employee_id=employee_id).all()
    return {"id": emp.id, "rates": [(r.effective_date, r.hourly_rate) for r in rates], "deductions": deductions or []}


def create_run(db: Session, run_key: str, preparer: str) -> DraftPayrollRun:
    if db.query(DraftPayrollRun).filter_by(run_key=run_key).first():
        raise ValueError("A run with this key already exists")
    run = DraftPayrollRun(run_key=run_key, status="draft", preparer=preparer)
    db.add(run)
    db.flush()
    _audit(db, run, "created", preparer)
    return run


def _audit(db: Session, run: DraftPayrollRun, event: str, actor: str, detail: str | None = None) -> None:
    db.add(DraftPayrollAudit(run_id=run.id, event=event, actor=actor, detail=detail))
    db.flush()


def add_pay(db: Session, run: DraftPayrollRun, employee_id: int, period_start: date,
            regular_hours, overtime_hours, *, overtime_multiplier, withholding_pct, employer_pct,
            deductions: list | None = None) -> DraftPayrollLine:
    """deductions: [{name, amount}] taken from this run's pay. When not given, the employee's
    standing deductions in force on the period start are used."""
    if run.status != "draft":
        raise ValueError("Only a draft run changes")
    if deductions is None:
        deductions = deductions_on(db, employee_id, period_start)
    pay = P.compute_pay(_employee_dict(db, employee_id, deductions), period_start, regular_hours, overtime_hours,
                        overtime_multiplier=overtime_multiplier, withholding_pct=withholding_pct, employer_pct=employer_pct)
    line = DraftPayrollLine(run_id=run.id, employee_id=employee_id, period_start=period_start,
                            gross=pay["gross"], withholding=pay["withholding"], employer_tax=pay["employer_tax"],
                            deductions=pay["deductions"], net=pay["net"], reversal=False)
    db.add(line)
    db.flush()
    return line


def approve(db: Session, run: DraftPayrollRun, by: str) -> None:
    if run.status != "draft":
        raise ValueError("Only a draft run can be approved")
    if by == run.preparer:
        raise ValueError("The preparer cannot approve their own run")
    run.status = "approved"
    run.approved_by = by
    _audit(db, run, "approved", by)


def pay(db: Session, run: DraftPayrollRun) -> None:
    if run.status != "approved":
        raise ValueError("Only an approved run is paid")
    run.status = "paid"
    _audit(db, run, "paid", run.approved_by)


def correct(db: Session, original: DraftPayrollRun, new_key: str, by: str, new_lines: list[dict],
            **rules) -> DraftPayrollRun:
    """new_lines: [{employee_id, period_start, regular_hours, overtime_hours}]"""
    if original.status != "paid":
        raise ValueError("Only a paid run is corrected this way")
    for line in db.query(DraftPayrollLine).filter_by(run_id=original.id, reversal=False).all():
        db.add(DraftPayrollLine(run_id=original.id, employee_id=line.employee_id, period_start=line.period_start,
                                gross=-line.gross, withholding=-line.withholding, employer_tax=-line.employer_tax,
                                deductions=-line.deductions, net=-line.net, reversal=True))
    original.status = "superseded"
    db.flush()
    _audit(db, original, "corrected", by, f"replaced by {new_key}")
    new = create_run(db, new_key, by)
    new.corrects_run_id = original.id
    _audit(db, new, "corrects", by, f"run {original.run_key}")
    for spec in new_lines:
        add_pay(db, new, spec["employee_id"], spec["period_start"], spec["regular_hours"],
                spec["overtime_hours"], deductions=spec.get("deductions"), **rules)
    return new


def live_net(db: Session, employee_id: int) -> Decimal:
    """Net pay standing for an employee. Every line counts: a superseded run's original
    lines and its reversal lines cancel to zero, so only the corrected runs remain."""
    return sum((Decimal(l.net) for l in db.query(DraftPayrollLine).filter_by(employee_id=employee_id).all()), Decimal("0"))


def duplicate_periods(db: Session, employee_id: int) -> list[date]:
    """Periods an employee is paid in more than once across live runs (a duplicate run)."""
    seen: dict[date, int] = {}
    for line in db.query(DraftPayrollLine).filter_by(employee_id=employee_id, reversal=False).all():
        run = db.get(DraftPayrollRun, line.run_id)
        if run.status == "superseded":
            continue
        seen[line.period_start] = seen.get(line.period_start, 0) + 1
    return sorted(p for p, n in seen.items() if n > 1)
