"""DRAFT M21.03. Expected: a valid output has no reasons; each defect gives its named
reason; repeated validation of the same bad output returns the identical list."""

from app.services.ai_output_validation import validate_output

ACCOUNTS = {"acct-cash", "acct-fees"}
GOOD = {"amount": "42.50", "date": "2025-02-28", "account_id": "acct-fees"}


def test_valid_output_is_accepted():
    assert validate_output(GOOD, ACCOUNTS) == []


def test_float_amount_is_rejected():
    assert "amount is not an exact decimal string" in validate_output({**GOOD, "amount": 42.5}, ACCOUNTS)


def test_impossible_date_is_rejected():
    assert "date is not a real calendar date" in validate_output({**GOOD, "date": "2025-02-30"}, ACCOUNTS)


def test_unknown_account_is_rejected():
    assert "account is not in the chart of accounts" in validate_output({**GOOD, "account_id": "made-up"}, ACCOUNTS)


def test_rejection_is_deterministic():
    bad = {"amount": "1e3", "date": "nope", "account_id": "x"}
    assert validate_output(bad, ACCOUNTS) == validate_output(bad, ACCOUNTS)
    assert len(validate_output(bad, ACCOUNTS)) == 3
