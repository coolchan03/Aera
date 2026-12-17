import unittest
from decimal import Decimal as D

from aera.receivables import Invoice, settle_with_fee, SettlementError


def inv(total="100.00"):
    return Invoice(invoice_id="INV-1", party_id="C1", total=D(total))


class MerchantFeeTests(unittest.TestCase):
    def test_invoice_settles_at_gross_and_fee_is_kept_separate(self):
        settled = settle_with_fee(inv(), payment_id="P1", gross="100.00", fee="3.20")
        self.assertEqual(settled.invoice.balance, D("0.00"))
        self.assertEqual(settled.invoice.status, "paid")
        self.assertEqual(settled.fee, D("3.20"))
        self.assertEqual(settled.net_deposit, D("96.80"))

    def test_gross_equals_net_plus_fee(self):
        s = settle_with_fee(inv(), "P1", "40.00", "1.46")
        self.assertEqual(s.net_deposit + s.fee, D("40.00"))

    def test_fee_larger_than_gross_is_rejected(self):
        with self.assertRaises(SettlementError):
            settle_with_fee(inv(), "P1", "10.00", "10.01")

    def test_negative_or_float_fee_is_rejected(self):
        for bad in ("-0.01", 1.5):
            with self.subTest(fee=bad), self.assertRaises(SettlementError):
                settle_with_fee(inv(), "P1", "10.00", bad)

    def test_zero_fee_is_allowed(self):
        self.assertEqual(settle_with_fee(inv(), "P1", "10.00", "0").net_deposit, D("10.00"))

    def test_fee_is_not_applied_to_the_invoice_balance(self):
        s = settle_with_fee(inv(), "P1", "60.00", "2.00")
        self.assertEqual(s.invoice.balance, D("40.00"))


if __name__ == "__main__":
    unittest.main()
