import unittest
from decimal import Decimal as D

from aera.checks import CheckRegister, CheckError


def reg():
    return CheckRegister("Checking", next_number=1001)


class CheckRegisterTests(unittest.TestCase):
    def test_numbers_are_assigned_sequentially(self):
        r, c1 = reg().issue("2026-01-05", "Synthetic Vendor A", D("100.00"))
        r, c2 = r.issue("2026-01-06", "Synthetic Vendor B", D("50.00"))
        self.assertEqual((c1.number, c2.number), (1001, 1002))
        self.assertEqual(r.next_number, 1003)

    def test_issued_check_starts_with_one_print_and_no_reprints(self):
        _, c = reg().issue("2026-01-05", "A", D("1.00"))
        self.assertEqual((c.status, c.print_count), ("issued", 1))

    def test_reprint_is_recorded_with_a_reason(self):
        r, c = reg().issue("2026-01-05", "A", D("1.00"))
        r = r.reprint(c.number, reason="printer jam", by="synthetic-user")
        check = r.get(c.number)
        self.assertEqual(check.print_count, 2)
        self.assertEqual(check.reprints[0], ("printer jam", "synthetic-user"))

    def test_reprint_without_reason_or_actor_is_rejected(self):
        r, c = reg().issue("2026-01-05", "A", D("1.00"))
        with self.assertRaises(CheckError):
            r.reprint(c.number, reason="", by="x")
        with self.assertRaises(CheckError):
            r.reprint(c.number, reason="jam", by="")

    def test_voided_check_cannot_be_reprinted_and_number_is_not_reused(self):
        r, c = reg().issue("2026-01-05", "A", D("1.00"))
        r = r.void(c.number, reason="wrong payee", by="x")
        self.assertEqual(r.get(c.number).status, "void")
        with self.assertRaises(CheckError):
            r.reprint(c.number, reason="jam", by="x")
        r, c2 = r.issue("2026-01-06", "B", D("2.00"))
        self.assertEqual(c2.number, 1002)

    def test_unknown_check_and_bad_amounts_are_rejected(self):
        with self.assertRaises(CheckError):
            reg().reprint(9999, reason="x", by="y")
        for bad in (D("0"), D("-1.00"), 5.0):
            with self.subTest(amount=bad), self.assertRaises(CheckError):
                reg().issue("2026-01-05", "A", bad)

    def test_register_operations_do_not_mutate_the_original(self):
        base = reg()
        base.issue("2026-01-05", "A", D("1.00"))
        self.assertEqual(base.next_number, 1001)
        self.assertEqual(base.checks, ())


if __name__ == "__main__":
    unittest.main()
