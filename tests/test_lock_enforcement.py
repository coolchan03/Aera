import unittest

from aera.controls import ControlError, check_postable, plan_reclassification, Entry, Line
from decimal import Decimal


class LockEnforcementTests(unittest.TestCase):
    def test_date_on_lock_boundary_is_rejected(self):
        with self.assertRaises(ControlError):
            check_postable("2026-03-31", closed_through="2026-03-31")

    def test_date_before_lock_is_rejected(self):
        with self.assertRaises(ControlError):
            check_postable("2026-02-14", closed_through="2026-03-31")

    def test_date_after_lock_is_allowed(self):
        check_postable("2026-04-01", closed_through="2026-03-31")

    def test_no_lock_allows_any_valid_date(self):
        check_postable("2000-01-01", closed_through=None)

    def test_invalid_date_is_rejected(self):
        with self.assertRaises(ControlError):
            check_postable("2026-02-30", closed_through=None)

    def test_reclassification_plan_uses_the_same_lock_rule(self):
        entry = Entry("E1", "2026-03-10", (Line("rent", Decimal("5.00")),
                                           Line("cash", Decimal("-5.00"))))
        with self.assertRaises(ControlError):
            plan_reclassification(entry, "rent", "supplies", "2026-03-31",
                                  approved=True, closed_through="2026-03-31")
