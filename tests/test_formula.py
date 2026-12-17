import unittest
from decimal import Decimal as D

from aera.formulas import evaluate, FormulaError

ROWS = {"revenue": D("500.00"), "cogs": D("200.00"), "expenses": D("100.00")}


class FormulaTests(unittest.TestCase):
    def test_arithmetic_over_named_rows_is_exact(self):
        self.assertEqual(evaluate("revenue - cogs - expenses", ROWS), D("200.00"))

    def test_ratio_uses_decimal_division(self):
        self.assertEqual(evaluate("(revenue - cogs) / revenue", ROWS), D("0.6"))

    def test_precedence_and_unary_minus(self):
        self.assertEqual(evaluate("-cogs + 2 * expenses", ROWS), D("0.00"))

    def test_division_by_zero_is_an_error_not_infinity(self):
        with self.assertRaises(FormulaError):
            evaluate("revenue / (cogs - 200)", ROWS)

    def test_unknown_row_is_rejected(self):
        with self.assertRaises(FormulaError):
            evaluate("revenue + nothing", ROWS)

    def test_function_calls_attributes_and_imports_are_rejected(self):
        for bad in ("__import__('os')", "revenue.real", "abs(cogs)", "open('x')", "[1,2]", "'a'"):
            with self.subTest(formula=bad), self.assertRaises(FormulaError):
                evaluate(bad, ROWS)

    def test_syntax_error_is_a_formula_error(self):
        with self.assertRaises(FormulaError):
            evaluate("revenue +", ROWS)

    def test_float_literals_are_kept_exact(self):
        self.assertEqual(evaluate("revenue * 0.1", ROWS), D("50.000"))


if __name__ == "__main__":
    unittest.main()
