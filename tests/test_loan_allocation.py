import unittest
from decimal import Decimal as D

from aera.loans import allocate_payment, LoanError


class AllocationTests(unittest.TestCase):
    def test_full_payment_covers_interest_fees_escrow_then_principal(self):
        a = allocate_payment("1000.00", interest_due="100.00", fees_due="25.00", escrow_due="200.00")
        self.assertEqual((a.interest, a.fees, a.escrow, a.principal), (D("100.00"), D("25.00"), D("200.00"), D("675.00")))
        self.assertFalse(a.shortfall)

    def test_allocations_always_add_up_to_the_payment(self):
        a = allocate_payment("333.33", "100.00", "25.00", "50.00")
        self.assertEqual(a.interest + a.fees + a.escrow + a.principal, D("333.33"))

    def test_short_payment_is_flagged_and_principal_is_zero(self):
        a = allocate_payment("120.00", interest_due="100.00", fees_due="25.00", escrow_due="200.00")
        self.assertTrue(a.shortfall)
        self.assertEqual(a.principal, D("0.00"))
        self.assertEqual((a.interest, a.fees), (D("100.00"), D("20.00")))

    def test_suggested_flag_marks_that_a_human_must_approve(self):
        self.assertTrue(allocate_payment("1000.00", "1.00", "0", "0").suggested)

    def test_manual_override_must_still_add_up(self):
        a = allocate_payment("1000.00", "100.00", "0", "0", manual={"interest": "100.00", "principal": "900.00"})
        self.assertFalse(a.suggested)
        self.assertEqual(a.principal, D("900.00"))
        with self.assertRaises(LoanError):
            allocate_payment("1000.00", "100.00", "0", "0", manual={"interest": "100.00", "principal": "899.99"})

    def test_negative_and_float_inputs_are_rejected(self):
        for args in (("-1.00", "0", "0", "0"), (100.0, "0", "0", "0"), ("100.00", "-1", "0", "0")):
            with self.subTest(args=args), self.assertRaises(LoanError):
                allocate_payment(*args)


if __name__ == "__main__":
    unittest.main()
