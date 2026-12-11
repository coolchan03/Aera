"""DRAFT M14.02 / M14.03: classification, book depreciation vs journal, separate tax schedules.

Hand-computed: cost 1200 over 12 months = 100.00 a month from 2026-01.
Cost 1000 over 3 months = 333.33, 333.33, 333.34. Land 5000 never depreciates.
Tax tables are SYNTHETIC test data, not a real rule.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.services.drafts import assets as A

EQUIP = {"cost": "1200", "in_service": date(2026, 1, 1), "classification": "depreciable",
         "reason": "office equipment", "life_months": 12, "jurisdiction": "XX"}


def test_a_depreciable_asset_needs_a_reason_and_a_life():
    with pytest.raises(ValueError):
        A.classify({**EQUIP, "reason": "  "})
    with pytest.raises(ValueError):
        A.classify({**EQUIP, "life_months": 0})
    with pytest.raises(ValueError):
        A.classify({**EQUIP, "classification": "maybe"})


def test_land_is_nondepreciable_with_a_reason_and_no_schedule():
    land = {"cost": "5000", "in_service": date(2026, 1, 1), "classification": "nondepreciable",
            "reason": "land is not used up", "life_months": None}
    assert A.book_schedule(A.classify(land)) == []


def test_straight_line_months_hand_computed():
    rows = A.book_schedule(A.classify(EQUIP))
    assert len(rows) == 12 and all(r["amount"] == D("100.00") for r in rows)
    assert rows[0]["month"] == "2026-01" and rows[-1]["month"] == "2026-12"
    three = A.book_schedule(A.classify({**EQUIP, "cost": "1000", "life_months": 3}))
    assert [r["amount"] for r in three] == [D("333.33"), D("333.33"), D("333.34")]


def test_book_depreciation_reconciles_to_the_journal():
    posted = {f"2026-{m:02d}": D("100.00") for m in range(1, 4)}  # Jan-Mar posted
    rec = A.reconcile_to_journal(A.classify(EQUIP), posted, "2026-03")
    assert rec["expected"] == D("300.00") and rec["booked"] == D("300.00") and rec["matches"]
    short = dict(posted, **{"2026-03": D("90.00")})
    rec = A.reconcile_to_journal(A.classify(EQUIP), short, "2026-03")
    assert rec["difference"] == D("-10.00") and not rec["matches"]


def test_tax_depreciation_uses_its_own_year_table_and_is_separate_from_book():
    tables = {("XX", 2026): {1: 20}, ("XX", 2027): {2: 32}}  # SYNTHETIC percentages
    book_before = A.book_schedule(A.classify(EQUIP))
    assert A.tax_depreciation(EQUIP, 2026, tables) == D("240.00")  # 1200 x 20%
    assert A.tax_depreciation(EQUIP, 2027, tables) == D("384.00")  # 1200 x 32%
    assert A.book_schedule(A.classify(EQUIP)) == book_before       # tax does not touch book


def test_a_year_with_no_tax_table_is_refused_not_assumed():
    with pytest.raises(LookupError):
        A.tax_depreciation(EQUIP, 2031, {("XX", 2026): {1: 20}})
