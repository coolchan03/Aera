"""DRAFT M19.03: restrictions, releases and donor report. Hand-computed in comments.

Gifts: Ann 1000 unrestricted (2026-01-05); Ben 500 purpose-restricted (2026-02-01);
Ann 300 unrestricted (2026-03-10). Release 200 of Ben's restricted money on 2026-04-01
(condition met 2026-03-20).
Net assets at 2026-04-30: unrestricted 1000 + 300 + 200 = 1500; restricted 500 - 200 = 300; total 1800.
"""

from decimal import Decimal as D

import pytest

from app.services.drafts import nonprofit as NP

GIFTS = [
    {"donor": "Ann", "amount": "1000", "restriction": "none", "date": "2026-01-05"},
    {"donor": "Ben", "amount": "500", "restriction": "purpose", "date": "2026-02-01"},
    {"donor": "Ann", "amount": "300", "restriction": "none", "date": "2026-03-10"},
]


def test_net_assets_split_by_restriction_after_a_met_release():
    rel = [{"amount": "200", "condition_met_on": "2026-03-20", "date": "2026-04-01"}]
    na = NP.net_assets(GIFTS, rel, "2026-04-30")
    assert na == {"without_restriction": D("1500"), "with_restriction": D("300"), "total": D("1800")}


def test_a_release_before_its_condition_is_refused():
    rel = [{"amount": "200", "condition_met_on": None, "date": "2026-04-01"}]
    with pytest.raises(ValueError):
        NP.net_assets(GIFTS, rel, "2026-04-30")


def test_the_donor_report_ties_to_the_contributions_in_the_books():
    assert NP.donor_report(GIFTS) == {"Ann": D("1300"), "Ben": D("500")}
    assert NP.reconcile_donors(GIFTS, "1800.00")["matches"] is True
    assert NP.reconcile_donors(GIFTS, "1700.00")["difference"] == D("-100.00")
