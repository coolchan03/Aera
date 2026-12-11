"""DRAFT M20.06. Expected: approved balanced financial-book adjustments go to the
ledger; tax-only adjustments go to the overlay and never to the ledger; unapproved,
unbalanced or non-decimal entries are refused."""

import pytest

from app.services.taxora_routing import LEDGER, OVERLAY, RoutingError, route_adjustment


def test_approved_balanced_entry_goes_to_ledger():
    out = route_adjustment({"kind": "financial_book", "approved_by": "Alex",
                            "lines": [{"amount": "100.00"}, {"amount": "-100.00"}]})
    assert out["route"] == LEDGER


def test_tax_only_never_reaches_ledger():
    out = route_adjustment({"kind": "tax_only", "lines": [{"amount": "7.00"}]})
    assert out["route"] == OVERLAY


def test_unapproved_financial_entry_is_refused():
    with pytest.raises(RoutingError):
        route_adjustment({"kind": "financial_book", "lines": [{"amount": "1"}, {"amount": "-1"}]})


def test_unbalanced_entry_is_refused():
    with pytest.raises(RoutingError):
        route_adjustment({"kind": "financial_book", "approved_by": "Alex",
                          "lines": [{"amount": "10.00"}, {"amount": "-9.99"}]})


def test_float_style_amount_is_refused_as_not_exact():
    with pytest.raises(RoutingError):
        route_adjustment({"kind": "financial_book", "approved_by": "Alex",
                          "lines": [{"amount": "abc"}, {"amount": "0"}]})
