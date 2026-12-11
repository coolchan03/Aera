"""M02.01 (BACKEND_CHECKLIST): each starter chart is built with no invented
opening balances. Chart-level evidence only: the seed is the source of the
company's starting accounts, and each entity family gets its own equity block.
Creating a full company from each chart is not covered here."""

from app.seed.chart_of_accounts import (
    CHART_OF_ACCOUNTS,
    EQUITY_SEEDS,
    chart_for_entity,
)


def test_every_starter_chart_has_unique_account_numbers():
    for family in list(EQUITY_SEEDS) + [""]:
        numbers = [e["account_number"] for e in chart_for_entity(family)]
        assert len(numbers) == len(set(numbers)), family


def test_each_family_gets_exactly_its_own_equity_block():
    for family, expected in EQUITY_SEEDS.items():
        equity = [
            (e["account_number"], e["name"])
            for e in chart_for_entity(family)
            if e["account_type"] == "equity"
        ]
        assert equity == expected, family


def test_no_starter_chart_seeds_an_opening_balance():
    for family in list(EQUITY_SEEDS) + [""]:
        for entry in chart_for_entity(family):
            assert "balance" not in entry and "opening_balance" not in entry, (family, entry)
            assert "Opening Balance" not in entry["name"], (family, entry)


def test_retained_earnings_is_in_every_starter_chart():
    for family in list(EQUITY_SEEDS) + [""]:
        names = [e["name"] for e in chart_for_entity(family)]
        assert "Retained Earnings" in names, family


def test_unknown_family_returns_the_default_chart():
    assert chart_for_entity("nope") == list(CHART_OF_ACCOUNTS)
