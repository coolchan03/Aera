import unittest
from decimal import Decimal as D

from aera.hoa import OwnerLedger, HoaError


def ledger():
    return OwnerLedger().assess("Unit 1", "2026-01", D("250.00"), "Monthly assessment") \
                        .assess("Unit 2", "2026-01", D("250.00"), "Monthly assessment")


class HoaTests(unittest.TestCase):
    def test_assessment_creates_an_owner_balance(self):
        self.assertEqual(ledger().balance("Unit 1"), D("250.00"))

    def test_payment_reduces_only_that_owners_balance(self):
        l = ledger().pay("Unit 1", D("100.00"), "2026-01-10", "check 55")
        self.assertEqual((l.balance("Unit 1"), l.balance("Unit 2")), (D("150.00"), D("250.00")))

    def test_same_unit_and_period_cannot_be_assessed_twice(self):
        with self.assertRaises(HoaError):
            ledger().assess("Unit 1", "2026-01", D("250.00"), "Monthly assessment")

    def test_overpayment_is_shown_as_an_explicit_credit_not_hidden(self):
        l = ledger().pay("Unit 1", D("300.00"), "2026-01-10", "check 56")
        self.assertEqual(l.balance("Unit 1"), D("-50.00"))
        self.assertEqual(l.credit_balance("Unit 1"), D("50.00"))
        self.assertEqual(l.credit_balance("Unit 2"), D("0"))

    def test_total_receivable_ignores_credits_and_sums_owed(self):
        l = ledger().pay("Unit 1", D("300.00"), "2026-01-10", "check 56")
        self.assertEqual(l.total_receivable(), D("250.00"))

    def test_statement_lists_charges_and_payments_in_order(self):
        l = ledger().pay("Unit 1", D("100.00"), "2026-01-10", "check 55")
        entries = l.statement("Unit 1")
        self.assertEqual([(e.kind, e.amount) for e in entries], [("assessment", D("250.00")), ("payment", D("-100.00"))])
        self.assertEqual(entries[-1].running_balance, D("150.00"))

    def test_unknown_unit_payment_is_rejected_and_bad_amounts_too(self):
        with self.assertRaises(HoaError):
            ledger().pay("Unit 9", D("1.00"), "2026-01-10", "x")
        for bad in (D("0"), D("-1"), 1.0):
            with self.subTest(amount=bad), self.assertRaises(HoaError):
                ledger().pay("Unit 1", bad, "2026-01-10", "x")


if __name__ == "__main__":
    unittest.main()
