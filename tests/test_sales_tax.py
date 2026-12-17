import unittest
from decimal import Decimal as D

from aera.salestax import calculate_sales_tax, SalesTaxError


class SalesTaxTests(unittest.TestCase):
    def test_tax_uses_the_base_state_rate_and_rounds_half_up(self):
        r = calculate_sales_tax("100.00", "California")
        self.assertEqual((r.rate_percent, r.tax, r.total), (D("6.00"), D("6.00"), D("106.00")))
        self.assertEqual(calculate_sales_tax("10.07", "Missouri").tax, D("0.43"))  # 10.07 * 4.225% = 0.42546

    def test_result_declares_that_local_tax_is_not_applied(self):
        r = calculate_sales_tax("100.00", "Texas")
        self.assertFalse(r.local_tax_applied)
        self.assertEqual(r.basis, "base state rate only")

    def test_zero_rate_states_yield_zero_tax(self):
        self.assertEqual(calculate_sales_tax("250.00", "Oregon").tax, D("0.00"))

    def test_exemption_requires_a_stated_reason_and_zeroes_the_tax(self):
        with self.assertRaises(SalesTaxError):
            calculate_sales_tax("100.00", "Ohio", exempt=True)
        r = calculate_sales_tax("100.00", "Ohio", exempt=True, exemption_reason="Resale certificate on file")
        self.assertEqual((r.tax, r.total, r.exemption_reason), (D("0.00"), D("100.00"), "Resale certificate on file"))

    def test_unknown_jurisdiction_is_rejected_not_defaulted(self):
        with self.assertRaises(SalesTaxError):
            calculate_sales_tax("100.00", "Atlantis")

    def test_float_negative_and_zero_amounts_are_rejected(self):
        for bad in (100.0, "-1.00", "0"):
            with self.subTest(amount=bad), self.assertRaises(SalesTaxError):
                calculate_sales_tax(bad, "Ohio")

    def test_every_supported_jurisdiction_computes_without_error(self):
        from aera.state_rates import STATE_RATES
        for name in STATE_RATES:
            with self.subTest(jurisdiction=name):
                self.assertGreaterEqual(calculate_sales_tax("100.00", name).tax, D("0"))


if __name__ == "__main__":
    unittest.main()
