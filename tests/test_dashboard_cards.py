"""Dashboard summary cards (redesign spec 13). Draft tests."""

from decimal import Decimal

from app.services.dashboard_cards import company_is_empty, overview_cards, summary_card


def test_no_prior_amount_means_no_comparison():
    card = summary_card("Cash", Decimal("100"), "/x")
    assert card["change"] is None


def test_zero_prior_amount_is_not_a_growth_figure():
    card = summary_card("Cash", Decimal("100"), "/x", prior_amount=Decimal("0"))
    assert card["change"] is None


def test_comparison_is_computed_from_a_real_prior_amount():
    card = summary_card("Cash", Decimal("150"), "/x", prior_amount=Decimal("100"))
    assert card["change"]["amount"] == Decimal("50")
    assert card["change"]["percent"] == Decimal("50.0")


def test_empty_company_reads_as_empty_with_zero_cards():
    cards = overview_cards({})
    assert cards["empty"] is True
    assert cards["cash"]["amount"] == Decimal("0")
    assert cards["cash"]["change"] is None


def test_company_with_money_is_not_empty():
    assert company_is_empty([Decimal("0"), Decimal("12.50")]) is False
    assert overview_cards({"cash": "12.50"})["empty"] is False


def test_each_card_links_to_its_report():
    cards = overview_cards({})
    assert cards["receivables"]["report_link"] == "/reports/ar-aging"
