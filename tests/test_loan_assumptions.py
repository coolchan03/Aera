import unittest
from datetime import date
from decimal import Decimal

from aera.loans import AssumptionHistory, LoanError, simple_interest_for_days


class DayCountTests(unittest.TestCase):
    def test_interest_uses_the_caller_supplied_basis_exactly(self):
        # 1000.00 * 0.12 * 30 / 360 = 10.00 ; basis is supplied by the caller, not hardcoded
        self.assertEqual(simple_interest_for_days(Decimal("1000.00"), Decimal("0.12"), 30, 360),
                         Decimal("10.00"))

    def test_rounds_half_up_to_cents(self):
        # 1000 * 0.10 * 1 / 365 = 0.27397... -> 0.27
        self.assertEqual(simple_interest_for_days(Decimal("1000"), Decimal("0.10"), 1, 365), Decimal("0.27"))

    def test_rejects_float_and_invalid_basis(self):
        with self.assertRaises(LoanError):
            simple_interest_for_days(1000.0, Decimal("0.12"), 30, 360)
        with self.assertRaises(LoanError):
            simple_interest_for_days(Decimal("1000"), Decimal("0.12"), 30, 0)
        with self.assertRaises(LoanError):
            simple_interest_for_days(Decimal("1000"), Decimal("0.12"), -1, 360)


class AssumptionHistoryTests(unittest.TestCase):
    def test_recording_returns_a_new_history_and_keeps_the_old_one(self):
        h0 = AssumptionHistory()
        h1 = h0.record(date(2026, 1, 1), Decimal("0.05"), "Synthetic note, section 1")
        h2 = h1.record(date(2026, 7, 1), Decimal("0.06"), "Synthetic rate reset notice")
        self.assertEqual(len(h0.entries), 0)
        self.assertEqual(len(h1.entries), 1)
        self.assertEqual(len(h2.entries), 2)

    def test_rate_in_effect_on_a_date_comes_from_history(self):
        h = (AssumptionHistory()
             .record(date(2026, 1, 1), Decimal("0.05"), "s1")
             .record(date(2026, 7, 1), Decimal("0.06"), "s2"))
        self.assertEqual(h.rate_on(date(2026, 3, 15)), Decimal("0.05"))
        self.assertEqual(h.rate_on(date(2026, 7, 1)), Decimal("0.06"))
        with self.assertRaises(LoanError):
            h.rate_on(date(2025, 12, 31))

    def test_out_of_order_or_duplicate_effective_dates_are_rejected(self):
        h = AssumptionHistory().record(date(2026, 7, 1), Decimal("0.06"), "s2")
        with self.assertRaises(LoanError):
            h.record(date(2026, 1, 1), Decimal("0.05"), "s1")
        with self.assertRaises(LoanError):
            h.record(date(2026, 7, 1), Decimal("0.07"), "dup")

    def test_source_text_is_required(self):
        with self.assertRaises(LoanError):
            AssumptionHistory().record(date(2026, 1, 1), Decimal("0.05"), "")


if __name__ == "__main__":
    unittest.main()
