"""DRAFT M17.02 - M17.04. Synthetic amounts and rule versions; hand-computed in comments."""

from datetime import date
from decimal import Decimal as D

import pytest

from app.services.drafts import filing_records as FR
from app.services.drafts import payroll_reports as PR
from app.services.drafts import sales_tax_recon as SR


# ---- M17.02 payroll reports by jurisdiction and quarter
PAY = [
    {"jurisdiction": "CA", "pay_date": date(2026, 2, 13), "kind": "withholding", "amount": "100.00"},
    {"jurisdiction": "CA", "pay_date": date(2026, 3, 27), "kind": "withholding", "amount": "50.00"},
    {"jurisdiction": "CA", "pay_date": date(2026, 5, 8), "kind": "withholding", "amount": "200.00"},
    {"jurisdiction": "CA", "pay_date": date(2025, 12, 31), "kind": "withholding", "amount": "999.00"},  # other year
]


def test_quarter_totals_by_jurisdiction_and_kind_hand_computed():
    rep = PR.report(PAY, 2026)
    assert rep[("CA", "2026-Q1", "withholding")] == D("150.00")   # 100 + 50
    assert rep[("CA", "2026-Q2", "withholding")] == D("200.00")
    assert ("CA", "2025-Q4", "withholding") not in rep            # the other year is excluded


def test_the_books_are_checked_against_the_report():
    rep = PR.report(PAY, 2026)
    ok = PR.reconcile(rep, {("CA", "2026-Q1", "withholding"): "150.00", ("CA", "2026-Q2", "withholding"): "200.00"})
    assert ok["matches"] is True
    bad = PR.reconcile(rep, {("CA", "2026-Q1", "withholding"): "150.00", ("CA", "2026-Q2", "withholding"): "190.00"})
    assert bad["differences"] == {("CA", "2026-Q2", "withholding"): D("-10.00")}


# ---- M17.03 sales and use tax: collected vs remitted, nexus
COLLECTED = [
    {"jurisdiction": "CityA", "period": "2026-02", "estimated_tax": "70.00"},
    {"jurisdiction": "CityA", "period": "2026-03", "estimated_tax": "35.00"},
    {"jurisdiction": "StateB", "period": "2026-03", "estimated_tax": "20.00"},
]
REMITS = [{"jurisdiction": "CityA", "period": "2026-02", "amount": "70.00"},
          {"jurisdiction": "CityA", "period": "2026-03", "amount": "30.00"}]


def test_balances_are_collected_less_remitted_and_nexus_is_flagged():
    rec = SR.reconcile(COLLECTED, REMITS, registered={"CityA"})
    bal = {(l["jurisdiction"], l["period"]): l["balance"] for l in rec["lines"]}
    assert bal[("CityA", "2026-02")] == D("0.00")
    assert bal[("CityA", "2026-03")] == D("5.00")     # 35 collected, 30 paid
    assert bal[("StateB", "2026-03")] == D("20.00")   # collected, not yet remitted
    assert rec["total_balance"] == D("25.00")
    assert rec["nexus_flags"] == ["StateB"]           # sells there, not registered


# ---- M17.04 rules history, filing records, unsupported coverage
RULES = {"CityA": [(date(2026, 1, 1), {"version": "A-2026a"}), (date(2026, 7, 1), {"version": "A-2026b"})]}


def test_a_filing_uses_the_rule_in_force_on_its_date_and_amendments_keep_the_original():
    led = FR.FilingLedger(RULES)
    f1 = led.file("CityA", "2026-03", "35.00", date(2026, 4, 20))
    assert f1["rule_version"] == "A-2026a"
    f2 = led.file("CityA", "2026-03", "40.00", date(2026, 8, 1), replaces=f1["id"])
    assert f2["replaces"] == f1["id"] and f2["rule_version"] == "A-2026b"
    assert [f["amount"] for f in led.history("CityA", "2026-03")] == ["35.00", "40.00"]


def test_unsupported_coverage_and_missing_rules_are_refused():
    led = FR.FilingLedger(RULES)
    with pytest.raises(LookupError):
        led.file("StateZ", "2026-03", "1.00", date(2026, 4, 20))
    with pytest.raises(LookupError):
        led.file("CityA", "2025-12", "1.00", date(2025, 6, 1))  # before any rule
    with pytest.raises(LookupError):
        led.file("CityA", "2026-03", "1.00", date(2026, 4, 1), replaces="F99")
