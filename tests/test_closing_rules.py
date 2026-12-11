"""Closing-rule checks (redesign spec 19). Draft tests."""

from app.services.closing_rules import ClosingRule, check_rule

TYPES = {
    "4000": "income",
    "5000": "expense",
    "3000": "equity",
    "3100": "equity",
    "3900": "temporary_equity",
    "1000": "asset",
}


def good_rule(**over):
    base = dict(sources=["4000", "5000"], destination="3000", frequency="yearly", closing_date="2026-12-31")
    base.update(over)
    return ClosingRule(**base)


def test_a_complete_rule_has_no_problems():
    assert check_rule(good_rule(), TYPES) == []


def test_an_asset_cannot_be_a_source():
    problems = check_rule(good_rule(sources=["1000"]), TYPES)
    assert any("temporary accounts only" in p for p in problems)


def test_destination_must_be_equity():
    problems = check_rule(good_rule(destination="4000"), TYPES)
    assert "The destination must be an equity account." in problems


def test_missing_date_frequency_and_sources_are_reported():
    problems = check_rule(ClosingRule(), TYPES)
    assert "Pick at least one source account." in problems
    assert "Set the closing date." in problems
    assert any("Frequency" in p for p in problems)


def test_unknown_accounts_are_reported():
    assert any("does not exist" in p for p in check_rule(good_rule(sources=["9999"]), TYPES))
