"""Section 17 custom formulas and comparative dates (rough drafts)."""

import pytest

from app.services.report_formulas import evaluate, validate


def test_formula_over_row_totals():
    rows = {"income": 1000.0, "cogs": 200.0, "expenses": 300.0}
    assert evaluate("income - cogs - expenses", rows) == 500.0
    assert evaluate("(income - cogs) / income * 100", rows) == 80.0
    assert evaluate("-expenses + 1", rows) == -299.0


def test_missing_name_and_zero_divisor_give_none():
    assert evaluate("income + other", {"income": 1.0}) is None
    assert evaluate("income / expenses", {"income": 1.0, "expenses": 0.0}) is None


@pytest.mark.parametrize("bad", [
    "", "__import__('os')", "income.real", "income[0]", "lambda: 1", "a ** 2", "1 < 2", "x" * 201, "Income+", "True",
])
def test_unsafe_or_invalid_formulas_are_refused(bad):
    with pytest.raises(ValueError):
        validate(bad)
