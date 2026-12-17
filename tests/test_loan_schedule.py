import unittest
from decimal import Decimal as D

from aera.loans import amortization_schedule, LoanError


class LoanScheduleTests(unittest.TestCase):
    def test_first_period_interest_and_principal_for_fixed_rate(self):
        rows = amortization_schedule(principal="1000.00", annual_rate="0.12", periods=12)
        first = rows[0]
        self.assertEqual(first.interest, D("10.00"))
        self.assertEqual(first.payment, D("88.85"))
        self.assertEqual(first.principal, D("78.85"))

    def test_schedule_retires_principal_exactly(self):
        rows = amortization_schedule(principal="1000.00", annual_rate="0.12", periods=12)
        self.assertEqual(sum(r.principal for r in rows), D("1000.00"))
        self.assertEqual(rows[-1].closing_balance, D("0.00"))

    def test_each_row_payment_equals_interest_plus_principal(self):
        for row in amortization_schedule(principal="1000.00", annual_rate="0.12", periods=12):
            self.assertEqual(row.payment, row.interest + row.principal)

    def test_zero_rate_splits_principal_evenly_without_interest(self):
        rows = amortization_schedule(principal="120.00", annual_rate="0", periods=12)
        self.assertTrue(all(r.interest == D("0.00") for r in rows))
        self.assertEqual(rows[0].payment, D("10.00"))

    def test_non_positive_principal_or_periods_is_rejected(self):
        with self.assertRaises(LoanError):
            amortization_schedule(principal="0", annual_rate="0.1", periods=12)
        with self.assertRaises(LoanError):
            amortization_schedule(principal="100", annual_rate="0.1", periods=0)

    def test_float_inputs_are_rejected_to_keep_money_exact(self):
        with self.assertRaises(LoanError):
            amortization_schedule(principal=1000.0, annual_rate="0.12", periods=12)


if __name__ == "__main__":
    unittest.main()
