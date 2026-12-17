import unittest
from decimal import Decimal as D

from aera.loans import schedule_with_extra, amortization_schedule, LoanError


class ExtraPrincipalTests(unittest.TestCase):
    def test_extra_principal_shortens_the_loan(self):
        base = amortization_schedule("1000.00", "0.12", 12)
        faster = schedule_with_extra("1000.00", "0.12", 12, extra={3: "200.00"})
        self.assertLess(len(faster), len(base))
        self.assertEqual(faster[-1].closing_balance, D("0.00"))

    def test_extra_is_recorded_on_its_period_and_counted_as_principal(self):
        rows = schedule_with_extra("1000.00", "0.12", 12, extra={3: "200.00"})
        self.assertEqual(rows[2].extra_principal, D("200.00"))
        self.assertEqual(sum((r.principal + r.extra_principal for r in rows), D("0")), D("1000.00"))

    def test_total_interest_is_lower_than_without_extra(self):
        base = sum((r.interest for r in amortization_schedule("1000.00", "0.12", 12)), D("0"))
        faster = sum((r.interest for r in schedule_with_extra("1000.00", "0.12", 12, extra={3: "200.00"})), D("0"))
        self.assertLess(faster, base)

    def test_extra_larger_than_balance_is_capped_at_the_balance(self):
        rows = schedule_with_extra("100.00", "0.12", 12, extra={1: "5000.00"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].closing_balance, D("0.00"))
        self.assertEqual(rows[0].extra_principal, D("100.00") - rows[0].principal)

    def test_invalid_extra_inputs_are_rejected(self):
        for bad in ({0: "1.00"}, {13: "1.00"}, {2: "-1.00"}, {2: 5.0}):
            with self.subTest(extra=bad), self.assertRaises(LoanError):
                schedule_with_extra("1000.00", "0.12", 12, extra=bad)

    def test_no_extra_matches_the_plain_schedule(self):
        plain = amortization_schedule("1000.00", "0.12", 12)
        same = schedule_with_extra("1000.00", "0.12", 12, extra={})
        self.assertEqual([r.closing_balance for r in plain], [r.closing_balance for r in same])


if __name__ == "__main__":
    unittest.main()
