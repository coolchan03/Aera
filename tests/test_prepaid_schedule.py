import unittest
from decimal import Decimal as D

from aera.schedules import prepaid_schedule, release_for_period, ScheduleError


class PrepaidTests(unittest.TestCase):
    def test_releases_sum_exactly_to_the_prepaid_amount(self):
        rows = prepaid_schedule("100.00", start="2026-01", months=3)
        self.assertEqual([r.period for r in rows], ["2026-01", "2026-02", "2026-03"])
        self.assertEqual([r.amount for r in rows], [D("33.33"), D("33.33"), D("33.34")])
        self.assertEqual(sum((r.amount for r in rows), D("0")), D("100.00"))

    def test_schedule_crosses_a_year_boundary(self):
        rows = prepaid_schedule("120.00", start="2026-11", months=4)
        self.assertEqual([r.period for r in rows], ["2026-11", "2026-12", "2027-01", "2027-02"])

    def test_release_returns_the_scheduled_amount_once(self):
        rows = prepaid_schedule("100.00", "2026-01", 3)
        amount, done = release_for_period(rows, "2026-02", already_released=frozenset())
        self.assertEqual(amount, D("33.33"))
        self.assertEqual(done, frozenset({"2026-02"}))

    def test_duplicate_release_run_is_rejected(self):
        rows = prepaid_schedule("100.00", "2026-01", 3)
        with self.assertRaises(ScheduleError):
            release_for_period(rows, "2026-02", already_released=frozenset({"2026-02"}))

    def test_period_outside_schedule_is_rejected(self):
        rows = prepaid_schedule("100.00", "2026-01", 3)
        with self.assertRaises(ScheduleError):
            release_for_period(rows, "2026-04", already_released=frozenset())

    def test_float_amount_and_bad_months_are_rejected(self):
        with self.assertRaises(ScheduleError):
            prepaid_schedule(100.0, "2026-01", 3)
        with self.assertRaises(ScheduleError):
            prepaid_schedule("100.00", "2026-01", 0)
        with self.assertRaises(ScheduleError):
            prepaid_schedule("100.00", "2026-13", 3)


if __name__ == "__main__":
    unittest.main()
