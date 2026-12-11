"""DRAFT M19.04: government-wide net position from fund balances and declared treatments.

Funds: general 500, capital projects 300 -> fund total 800.
Declared: capital assets 2000 (added), long-term debt 1200 (subtracted): adjustments +800.
Net position = 800 + 800 = 1600.
"""

from decimal import Decimal as D

import pytest

from app.services.drafts import govfunds as G


def test_government_wide_net_position_hand_computed():
    net = G.government_wide({"general": D("500"), "capital_projects": D("300")},
                            {"capital_assets": D("2000"), "long_term_debt": D("1200")})
    assert net == {"fund_total": D("800"), "adjustments": D("800"), "net_position": D("1600")}
    assert G.reconcile(net, "1600.00")["matches"] is True


def test_an_undeclared_adjustment_is_refused():
    with pytest.raises(ValueError):
        G.government_wide({"general": D("500")}, {"accrued_interest": D("10")})


def test_a_difference_to_the_books_is_reported():
    net = G.government_wide({"general": D("500")}, {"capital_assets": D("100")})
    assert G.reconcile(net, "550.00")["difference"] == D("-50.00")  # books 550 minus computed 600
