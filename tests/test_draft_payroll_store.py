"""DRAFT persisted payroll (M16.01-M16.04), against the real database session.

Synthetic rate and percentages. Hand-computed:
- Rate 22.00 from 2026-07-01. 80 regular + 5 overtime at 1.5x: gross 1925.00, withholding 192.50,
  employer tax 147.26, deductions 75.00, net 1657.50.
- Correction to 80 regular, 0 overtime: gross 1760.00, withholding 176.00, employer tax 134.64,
  deductions 75.00, net 1509.00.
Live net after the correction = 1509.00 (original 1657.50 reversed by its own negated lines).
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.models.draft_payroll import DraftPayRate, DraftPayrollAudit, DraftPayrollLine
from app.services.drafts import payroll_store as PS

KW = {"overtime_multiplier": "1.5", "withholding_pct": "10", "employer_pct": "7.65"}
HEALTH = [{"name": "health", "amount": "75.00"}]


def _emp(db):
    e = PS.add_employee(db, "Dana Synthetic")
    PS.set_rate(db, e.id, date(2026, 7, 1), D("22.00"))
    return e


def test_employees_and_effective_dated_rates_persist_and_refuse_a_duplicate_date(db_session):
    e = _emp(db_session)
    PS.set_rate(db_session, e.id, date(2026, 9, 1), D("23.00"))
    db_session.commit()
    assert sorted(r.effective_date for r in db_session.query(DraftPayRate).all()) == [date(2026, 7, 1), date(2026, 9, 1)]
    with pytest.raises(ValueError):
        PS.set_rate(db_session, e.id, date(2026, 9, 1), D("24.00"))


def test_a_run_is_approved_by_someone_else_and_paid_with_its_audit_trail(db_session):
    e = _emp(db_session)
    run = PS.create_run(db_session, "R1", "Preparer")
    PS.add_pay(db_session, run, e.id, date(2026, 7, 1), "80", "5", deductions=HEALTH, **KW)
    with pytest.raises(ValueError):
        PS.approve(db_session, run, "Preparer")
    PS.approve(db_session, run, "Reviewer A")
    PS.pay(db_session, run)
    db_session.commit()
    line = db_session.query(DraftPayrollLine).filter_by(run_id=run.id).one()
    assert (line.gross, line.net) == (D("1925.00"), D("1657.50"))
    events = [a.event for a in db_session.query(DraftPayrollAudit).filter_by(run_id=run.id).order_by(DraftPayrollAudit.id)]
    assert events == ["created", "approved", "paid"]


def test_a_correction_keeps_the_original_run_and_its_audit_trail(db_session):
    e = _emp(db_session)
    run = PS.create_run(db_session, "R1", "Preparer")
    PS.add_pay(db_session, run, e.id, date(2026, 7, 1), "80", "5", deductions=HEALTH, **KW)
    PS.approve(db_session, run, "Reviewer A")
    PS.pay(db_session, run)
    new = PS.correct(db_session, run, "R2", "Reviewer A",
                     [{"employee_id": e.id, "period_start": date(2026, 7, 1), "regular_hours": "80", "overtime_hours": "0", "deductions": HEALTH}],
                     **KW)
    db_session.commit()
    assert run.status == "superseded" and new.corrects_run_id == run.id
    orig_lines = db_session.query(DraftPayrollLine).filter_by(run_id=run.id, reversal=False).all()
    assert len(orig_lines) == 1 and orig_lines[0].net == D("1657.50")  # never edited
    reversal = db_session.query(DraftPayrollLine).filter_by(run_id=run.id, reversal=True).one()
    assert reversal.net == D("-1657.50")
    new_line = db_session.query(DraftPayrollLine).filter_by(run_id=new.id).one()
    assert (new_line.gross, new_line.withholding, new_line.employer_tax, new_line.net) == (D("1760.00"), D("176.00"), D("134.64"), D("1509.00"))
    audit = [a.event for a in db_session.query(DraftPayrollAudit).filter_by(run_id=run.id).order_by(DraftPayrollAudit.id)]
    assert audit == ["created", "approved", "paid", "corrected"]


def test_reconciliation_across_runs_sees_the_correction_and_a_duplicate_run(db_session):
    e = _emp(db_session)
    run = PS.create_run(db_session, "R1", "Preparer")
    PS.add_pay(db_session, run, e.id, date(2026, 7, 1), "80", "5", deductions=HEALTH, **KW)
    PS.approve(db_session, run, "Reviewer A")
    PS.pay(db_session, run)
    PS.correct(db_session, run, "R2", "Reviewer A",
               [{"employee_id": e.id, "period_start": date(2026, 7, 1), "regular_hours": "80", "overtime_hours": "0", "deductions": HEALTH}], **KW)
    db_session.commit()
    assert PS.live_net(db_session, e.id) == D("1509.00")
    assert PS.duplicate_periods(db_session, e.id) == []
    dup = PS.create_run(db_session, "R3", "Preparer")
    PS.add_pay(db_session, dup, e.id, date(2026, 7, 1), "80", "0", deductions=HEALTH, **KW)
    db_session.commit()
    assert PS.duplicate_periods(db_session, e.id) == [date(2026, 7, 1)]


def test_a_pay_date_before_any_rate_is_refused(db_session):
    e = _emp(db_session)
    run = PS.create_run(db_session, "R9", "Preparer")
    with pytest.raises(ValueError):
        PS.add_pay(db_session, run, e.id, date(2026, 6, 1), "80", "0", **KW)
