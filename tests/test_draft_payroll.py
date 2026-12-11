"""DRAFT M16.01 - M16.04: payroll. Rates and percentages are SYNTHETIC test inputs.

Hand-computed: rate 20.00 until 2026-06-30, 22.00 from 2026-07-01.
Period 2026-07-01: 80 regular hours x 22 = 1760.00; 5 overtime x 22 x 1.5 = 165.00; gross 1925.00.
Withholding 10% = 192.50; health deduction 75.00; net 1657.50.
Employer tax 7.65% = 147.26 (1925 x 0.0765 = 147.2625, rounded).
Journal: wages Dr 1925 + 147.26 = 2072.26. Credits: withholding 192.50, employer tax 147.26,
deductions 75.00, net 1657.50 = 2072.26. Balanced.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.services.drafts import payroll as P

EMP = {"id": "E1", "rates": [(date(2026, 1, 1), "20.00"), (date(2026, 7, 1), "22.00")],
       "deductions": [{"name": "health", "amount": "75.00"}]}
KW = {"overtime_multiplier": "1.5", "withholding_pct": "10", "employer_pct": "7.65"}


def _pay(start=date(2026, 7, 1)):
    return P.compute_pay(EMP, start, "80", "5", **KW)


def test_effective_dated_rates_pick_the_rate_in_force():
    assert P.rate_on(EMP, date(2026, 3, 1)) == D("20.00")
    assert P.rate_on(EMP, date(2026, 7, 1)) == D("22.00")


def test_overtime_and_deductions_hand_computed():
    p = _pay()
    assert p["regular"] == D("1760.00") and p["overtime"] == D("165.00")
    assert p["gross"] == D("1925.00") and p["withholding"] == D("192.50")
    assert p["net"] == D("1657.50") and p["employer_tax"] == D("147.26")


def test_the_journal_for_a_run_balances_and_reconciles_to_net():
    lines = P.journal_lines(_pay())
    rec = P.reconcile(lines)
    assert rec["debits"] == D("2072.26") and rec["credits"] == D("2072.26") and rec["balanced"]
    net = next(l for l in lines if l["account"] == "net_pay_payable")["credit"]
    assert net == D("1657.50")


def test_a_run_is_approved_by_someone_else_before_checks_go_out():
    run = P.PayrollRun("R1", "Preparer")
    run.add_pay(_pay())
    with pytest.raises(ValueError):
        run.issue([{"employee_id": "E1", "method": "check", "amount": "1657.50"}])
    with pytest.raises(ValueError):
        run.approve("Preparer")
    run.approve("Reviewer A")
    run.issue([{"employee_id": "E1", "method": "check", "amount": "1657.50"},
               {"employee_id": "E2", "method": "direct_deposit", "amount": "100.00", "account_ref": "acct-ending-1111"}])
    assert run.checks == [{"employee_id": "E1", "amount": D("1657.50")}]
    assert run.direct_deposits[0]["account_ref"] == "acct-ending-1111"


def test_a_paid_run_is_corrected_without_losing_the_original():
    run = P.PayrollRun("R1", "Preparer")
    run.add_pay(_pay())
    run.approve("Reviewer A")
    run.pay()
    fixed = _pay()  # the corrected pay: here the same figures, to show the trail
    new = run.correct("R2", "Reviewer A", [fixed])
    assert run.status == "superseded"
    assert run.history[-1]["replaced_by"] == "R2"
    assert new.status == "draft" and new.lines[0]["net"] == D("1657.50")
    assert new.history[1]["reversal_net"] == D("-1657.50")
