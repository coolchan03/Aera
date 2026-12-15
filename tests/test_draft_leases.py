"""DRAFT M14.04: lease commencement, payments, modification, termination.

Hand-computed: 12 months at 1000 = 12000 declared. Modified from month 7 to 1200:
months 1-6 at 1000 = 6000, months 7-12 at 1200 = 7200; full term 13200.
Terminated after month 9: scheduled 6000 + 3 x 1200 = 9600; cancelled months 10-12 = 3600.
"""

from decimal import Decimal as D

import pytest

from app.services.drafts import leases


def test_a_plain_lease_matches_its_declared_total():
    rec = leases.reconcile({"term_months": 12, "payment": "1000", "declared_total": "12000"})
    assert rec["full_term_total"] == D("12000") and rec["matches_declared"] is True


def test_a_modification_changes_the_payments_from_its_period():
    rows = leases.schedule({"term_months": 12, "payment": "1000", "modifications": [(7, "1200")]})
    assert rows[5]["payment"] == D("1000") and rows[6]["payment"] == D("1200")
    rec = leases.reconcile({"term_months": 12, "payment": "1000", "modifications": [(7, "1200")], "declared_total": "13200"})
    assert rec["full_term_total"] == D("13200") and rec["matches_declared"] is True


def test_termination_cuts_later_payments_and_reports_them_as_cancelled():
    rec = leases.reconcile({"term_months": 12, "payment": "1000", "modifications": [(7, "1200")], "terminate_after": 9})
    assert rec["scheduled_total"] == D("9600")
    assert rec["cancelled_total"] == D("3600")
    assert rec["scheduled_total"] + rec["cancelled_total"] == D("13200")


def test_a_declared_total_that_does_not_match_is_flagged():
    rec = leases.reconcile({"term_months": 12, "payment": "1000", "declared_total": "12500"})
    assert rec["matches_declared"] is False


def test_a_zero_month_lease_is_refused():
    with pytest.raises(ValueError):
        leases.schedule({"term_months": 0, "payment": "1000"})
