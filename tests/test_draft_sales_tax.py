"""DRAFT M17.05(a): sales-tax report by jurisdiction, month and location.

SYNTHETIC rates (CityA, CityZ) for the test only. Expected figures are
hand-computed in the comments.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.services.drafts import sales_tax as st

RULES = [
    {"jurisdiction": "CityA", "effective_from": date(2026, 1, 1), "effective_to": date(2026, 6, 30), "rate": "0.0700"},
    {"jurisdiction": "CityA", "effective_from": date(2026, 7, 1), "effective_to": None, "rate": "0.0750"},
]
SALES = [
    {"id": 1, "date": date(2026, 2, 10), "amount": "1000.00", "taxable": True, "location": "CityA"},
    {"id": 2, "date": date(2026, 3, 5), "amount": "500.00", "taxable": True, "location": "CityA"},
    {"id": 3, "date": date(2026, 3, 6), "amount": "200.00", "taxable": False, "location": "CityA"},
    {"id": 4, "date": date(2026, 7, 2), "amount": "400.00", "taxable": True, "location": "CityA"},
    {"id": 5, "date": date(2026, 3, 7), "amount": "300.00", "taxable": True, "location": None},
    {"id": 6, "date": date(2026, 3, 8), "amount": "100.00", "taxable": True, "location": "CityZ"},
    {"id": 7, "date": date(2025, 12, 1), "amount": "50.00", "taxable": True, "location": "CityA"},
]


def _row(report, j, period):
    return next(r for r in report["rows"] if r["jurisdiction"] == j and r["period"] == period)


def test_rows_by_jurisdiction_and_month_hand_computed():
    rep = st.sales_tax_report(RULES, SALES)
    # Feb 2026: 1000 x 7% = 70.00
    r = _row(rep, "CityA", "2026-02")
    assert (r["total_sales"], r["taxable_sales"], r["estimated_tax"]) == (D("1000.00"), D("1000.00"), D("70.00"))
    assert r["sale_ids"] == [1]
    # Mar 2026: total 500 + 200 = 700; taxable 500 x 7% = 35.00 (the 200 is exempt)
    r = _row(rep, "CityA", "2026-03")
    assert (r["total_sales"], r["taxable_sales"], r["estimated_tax"]) == (D("700.00"), D("500.00"), D("35.00"))
    assert r["sale_ids"] == [2, 3]
    # Jul 2026 uses the 7.50% rule: 400 x 7.5% = 30.00
    r = _row(rep, "CityA", "2026-07")
    assert (r["total_sales"], r["estimated_tax"]) == (D("400.00"), D("30.00"))


def test_flags_name_the_sales_that_could_not_be_placed():
    rep = st.sales_tax_report(RULES, SALES)
    flags = {f["sale_id"]: f["flag"] for f in rep["flags"]}
    assert flags[5] == "missing_location"          # no sale location
    assert flags[6] == "unsupported_jurisdiction"  # CityZ has no rules at all
    assert flags[7] == "missing_rule"              # Dec 2025: no rule covers that date


def test_every_sale_is_in_a_row_or_a_flag():
    rep = st.sales_tax_report(RULES, SALES)
    # sum of all sales: 1000+500+200+400+300+100+50 = 2550
    # rows 2150 = 1000 + 700 + 400 + 50 (Dec 2025 sits in its row, flagged missing_rule);
    # unplaced flags 300 (no location) + 100 (CityZ) = 400; 2150 + 400 = 2550
    assert sum(r["total_sales"] for r in rep["rows"]) == D("2150.00")
    assert st.reconcile(rep, SALES) == D("0")


def test_the_filing_package_drills_to_sale_ids():
    rep = st.sales_tax_report(RULES, SALES)
    pkg = st.filing_package(rep)
    march = next(p for p in pkg if p["period"] == "2026-03")
    assert march["sale_ids"] == [2, 3] and march["estimated_tax"] == D("35.00")


def test_overlapping_rules_are_refused():
    bad = RULES + [{"jurisdiction": "CityA", "effective_from": date(2026, 6, 1), "effective_to": None, "rate": "0.08"}]
    with pytest.raises(ValueError):
        st.sales_tax_report(bad, SALES)
