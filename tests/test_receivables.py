import unittest
from decimal import Decimal as D

from aera.receivables import Invoice, apply_payment, SettlementError


def inv(total="100.00"):
    return Invoice(invoice_id="INV-1", party_id="C1", total=D(total))


class SettlementTests(unittest.TestCase):
    def test_new_invoice_is_open_with_full_balance(self):
        self.assertEqual(inv().balance, D("100.00"))
        self.assertEqual(inv().status, "open")

    def test_partial_payment_leaves_partial_status_and_lineage(self):
        after = apply_payment(inv(), payment_id="P1", amount="40.00")
        self.assertEqual(after.balance, D("60.00"))
        self.assertEqual(after.status, "partial")
        self.assertEqual([p.payment_id for p in after.payments], ["P1"])

    def test_multiple_payments_settle_the_invoice(self):
        after = apply_payment(apply_payment(inv(), "P1", "40.00"), "P2", "60.00")
        self.assertEqual(after.balance, D("0.00"))
        self.assertEqual(after.status, "paid")

    def test_overpayment_is_rejected_not_absorbed(self):
        with self.assertRaises(SettlementError):
            apply_payment(inv(), "P1", "100.01")

    def test_reusing_a_payment_id_is_rejected(self):
        once = apply_payment(inv(), "P1", "10.00")
        with self.assertRaises(SettlementError):
            apply_payment(once, "P1", "10.00")

    def test_non_positive_or_float_amounts_are_rejected(self):
        for bad in ("0", "-5.00", 10.0):
            with self.subTest(amount=bad), self.assertRaises(SettlementError):
                apply_payment(inv(), "P9", bad)


if __name__ == "__main__":
    unittest.main()
