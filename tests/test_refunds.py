import unittest
from decimal import Decimal as D

from aera.receivables import Invoice, apply_payment, refund_payment, SettlementError


def paid(total="100.00"):
    return apply_payment(Invoice("INV-1", "C1", D(total)), "P1", total)


class RefundTests(unittest.TestCase):
    def test_partial_refund_reopens_balance_and_marks_partial(self):
        after = refund_payment(paid(), payment_id="P1", refund_id="R1", amount="30.00")
        self.assertEqual(after.balance, D("30.00"))
        self.assertEqual(after.status, "partial")
        self.assertEqual([(r.refund_id, r.payment_id) for r in after.refunds], [("R1", "P1")])

    def test_full_refund_returns_invoice_to_open(self):
        self.assertEqual(refund_payment(paid(), "P1", "R1", "100.00").status, "open")

    def test_refund_beyond_payment_is_rejected(self):
        once = refund_payment(paid(), "P1", "R1", "70.00")
        with self.assertRaises(SettlementError):
            refund_payment(once, "P1", "R2", "30.01")

    def test_refund_of_unknown_payment_is_rejected(self):
        with self.assertRaises(SettlementError):
            refund_payment(paid(), "NOPE", "R1", "1.00")

    def test_reusing_a_refund_id_is_rejected(self):
        once = refund_payment(paid(), "P1", "R1", "10.00")
        with self.assertRaises(SettlementError):
            refund_payment(once, "P1", "R1", "10.00")


if __name__ == "__main__":
    unittest.main()
