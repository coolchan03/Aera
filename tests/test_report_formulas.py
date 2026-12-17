import unittest
from decimal import Decimal

from aera.formulas import FormulaError, evaluate


COLUMNS = {
    "y2024": Decimal("200.00"),
    "y2025": Decimal("250.00"),
    "zero": Decimal("0"),
    "assets": Decimal("1000.00"),
    "liabilities": Decimal("400.00"),
}


class FormulaTests(unittest.TestCase):
    def test_cross_column_variance(self):
        self.assertEqual(evaluate("y2025 - y2024", COLUMNS), Decimal("50.00"))

    def test_ratio_and_percent_change(self):
        self.assertEqual(evaluate("ratio(liabilities, assets)", COLUMNS), Decimal("0.4"))
        self.assertEqual(evaluate("pct_change(y2024, y2025)", COLUMNS), Decimal("25"))

    def test_arithmetic_with_integer_literals_and_parentheses(self):
        self.assertEqual(evaluate("(assets - liabilities) * 2", COLUMNS), Decimal("1200.00"))

    def test_division_by_zero_is_an_explicit_error(self):
        with self.assertRaises(FormulaError):
            evaluate("y2024 / zero", COLUMNS)
        with self.assertRaises(FormulaError):
            evaluate("ratio(y2024, zero)", COLUMNS)
        with self.assertRaises(FormulaError):
            evaluate("pct_change(zero, y2024)", COLUMNS)

    def test_unknown_column_is_rejected(self):
        with self.assertRaises(FormulaError):
            evaluate("y2030 - y2024", COLUMNS)

    def test_attribute_access_is_rejected(self):
        with self.assertRaises(FormulaError):
            evaluate("y2024.__class__", COLUMNS)

    def test_calls_outside_the_allowlist_are_rejected(self):
        for bad in ("__import__('os')", "open('x')", "abs(y2024)"):
            with self.subTest(formula=bad), self.assertRaises(FormulaError):
                evaluate(bad, COLUMNS)

    def test_syntax_error_is_formula_error(self):
        with self.assertRaises(FormulaError):
            evaluate("y2024 +", COLUMNS)

