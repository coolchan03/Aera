import unittest
from decimal import Decimal as D

from aera.receivables import Invoice, apply_payment, apply_credit, SettlementError


def inv(total="100.00"):
    return Invoice(invoice_id="INV-1", party_id="C1", total=D(total))


class CreditTests(unittest.TestCase):
    def test_credit_reduces_balance_and_keeps_its_own_lineage(self):
        after = apply_credit(inv(), credit_id="CM-1", amount="25.00")
        self.assertEqual(after.balance, D("75.00"))
        self.assertEqual([c.credit_id for c in after.credits], ["CM-1"])
        self.assertEqual(after.payments, ())

    def test_payment_and_credit_together_settle_the_invoice(self):
        after = apply_payment(apply_credit(inv(), "CM-1", "25.00"), "P1", "75.00")
        self.assertEqual(after.balance, D("0.00"))
        self.assertEqual(after.status, "paid")

    def test_credit_larger_than_open_balance_is_rejected(self):
        with self.assertRaises(SettlementError):
            apply_credit(apply_payment(inv(), "P1", "90.00"), "CM-1", "10.01")

    def test_reusing_a_credit_id_is_rejected(self):
        once = apply_credit(inv(), "CM-1", "10.00")
        with self.assertRaises(SettlementError):
            apply_credit(once, "CM-1", "10.00")

    def test_credit_only_settlement_is_paid_not_partial(self):
        self.assertEqual(apply_credit(inv(), "CM-1", "100.00").status, "paid")


if __name__ == "__main__":
    unittest.main()
