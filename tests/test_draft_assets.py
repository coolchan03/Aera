"""DRAFT M14.01 - M14.03: fixed assets. Synthetic tax tables. Hand-computed in comments."""

from datetime import date
from decimal import Decimal as D

import pytest

from app.services.drafts import assets as A


def _truck():
    return {
        "cost": "10000",
        "in_service": date(2026, 2, 1),          # acquired Jan 10, in service Feb 1
        "improvements": [(date(2026, 6, 1), "2000")],
        "business_use": [(date(2026, 1, 1), "60"), (date(2026, 9, 1), "80")],
        "disposal": {"date": date(2027, 3, 15), "proceeds": "9000"},
        "jurisdiction": "XX",
        "classification": "depreciable",
        "reason": "vehicle used in the business",
        "life_months": 60,
    }


def test_cost_and_improvements_are_tracked_by_their_own_dates():
    t = _truck()
    assert A.basis_on(t, date(2026, 5, 31)) == D("10000")   # before the June improvement
    assert A.basis_on(t, date(2026, 12, 31)) == D("12000")  # 10000 + 2000


def test_business_use_changes_on_its_own_date():
    t = _truck()
    assert A.business_use_on(t, date(2026, 5, 31)) == D("60")
    assert A.business_use_on(t, date(2026, 12, 31)) == D("80")
    # business basis at 2026-12-31: 12000 x 80% = 9600.00
    assert A.business_basis_on(t, date(2026, 12, 31)) == D("9600.00")
    # at 2026-05-31: 10000 x 60% = 6000.00
    assert A.business_basis_on(t, date(2026, 5, 31)) == D("6000.00")


def test_not_in_service_until_the_service_date():
    t = _truck()
    assert A.in_service_on(t, date(2026, 1, 20)) is False  # acquired, not yet used
    assert A.in_service_on(t, date(2026, 2, 1)) is True


def test_disposal_gain_uses_the_adjusted_basis_at_disposal():
    # adjusted basis at disposal 12000; proceeds 9000 -> loss of 3000
    assert A.disposal_gain(_truck()) == D("-3000")
    assert A.in_service_on(_truck(), date(2027, 3, 15)) is False


def test_no_business_use_on_a_date_is_refused_not_assumed():
    with pytest.raises(ValueError):
        A.business_use_on({"business_use": [(date(2026, 6, 1), "50")]}, date(2026, 1, 1))
