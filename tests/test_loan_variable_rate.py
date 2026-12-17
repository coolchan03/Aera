import unittest
from decimal import Decimal as D

from aera.loans import variable_rate_schedule, amortization_schedule, LoanError


class VariableRateTests(unittest.TestCase):
    def test_no_changes_matches_the_fixed_rate_schedule(self):
        fixed = amortization_schedule("1000.00", "0.12", 12)
        var = variable_rate_schedule("1000.00", "0.12", 12, changes={})
        self.assertEqual([r.closing_balance for r in fixed], [r.closing_balance for r in var])

    def test_rate_increase_raises_later_payments_and_retires_exactly(self):
        var = variable_rate_schedule("1000.00", "0.12", 12, changes={7: "0.24"})
        self.assertGreater(var[8].payment, var[0].payment)
        self.assertEqual(var[-1].closing_balance, D("0.00"))
        self.assertEqual(sum((r.principal for r in var), D("0")), D("1000.00"))

    def test_rate_is_recorded_on_every_row(self):
        var = variable_rate_schedule("1000.00", "0.12", 12, changes={7: "0.24"})
        self.assertEqual({r.rate for r in var[:6]}, {D("0.12")})
        self.assertEqual({r.rate for r in var[6:]}, {D("0.24")})

    def test_interest_in_a_reset_period_uses_the_new_rate(self):
        var = variable_rate_schedule("1000.00", "0.12", 12, changes={7: "0.24"})
        self.assertEqual(var[6].interest, (var[5].closing_balance * D("0.24") / 12).quantize(D("0.01")))

    def test_each_payment_is_interest_plus_principal(self):
        for r in variable_rate_schedule("1000.00", "0.12", 12, changes={4: "0.06"}):
            self.assertEqual(r.payment, r.interest + r.principal)

    def test_invalid_changes_are_rejected(self):
        for bad in ({1: "0.10"}, {13: "0.10"}, {5: "-0.01"}, {5: 0.1}):
            with self.subTest(changes=bad), self.assertRaises(LoanError):
                variable_rate_schedule("1000.00", "0.12", 12, changes=bad)


if __name__ == "__main__":
    unittest.main()
