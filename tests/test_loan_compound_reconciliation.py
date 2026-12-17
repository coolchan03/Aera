import unittest
from decimal import Decimal

from aera.loans import LoanError, accrue_compound, amortization_schedule, reconcile_statement


class CompoundAccrualTests(unittest.TestCase):
    def test_compound_interest_capitalises_each_period_with_cent_rounding(self):
        result = accrue_compound(Decimal("1000.00"), Decimal("0.12"), 2, payments_per_year=12)
        self.assertEqual(result.balance, Decimal("1020.10"))
        self.assertEqual(result.interest, Decimal("20.10"))

    def test_compound_rejects_invalid_input(self):
        with self.assertRaises(LoanError):
            accrue_compound(Decimal("1000"), Decimal("0.12"), 0)
        with self.assertRaises(LoanError):
            accrue_compound(1000.0, Decimal("0.12"), 2)


class StatementReconciliationTests(unittest.TestCase):
    def test_matching_statement_has_no_differences(self):
        rows = amortization_schedule(Decimal("1000.00"), Decimal("0.12"), 3)
        result = reconcile_statement(rows, 1, interest=rows[0].interest, principal=rows[0].principal)
        self.assertTrue(result.matched)
        self.assertEqual(result.differences, {})

    def test_differences_are_statement_minus_schedule(self):
        rows = amortization_schedule(Decimal("1000.00"), Decimal("0.12"), 3)
        result = reconcile_statement(rows, 1, interest=rows[0].interest + Decimal("0.01"),
                                     principal=rows[0].principal)
        self.assertFalse(result.matched)
        self.assertEqual(result.differences, {"interest": Decimal("0.01")})

    def test_unknown_period_is_rejected(self):
        rows = amortization_schedule(Decimal("1000.00"), Decimal("0.12"), 3)
        with self.assertRaises(LoanError):
            reconcile_statement(rows, 4, interest=Decimal("0"), principal=Decimal("0"))
