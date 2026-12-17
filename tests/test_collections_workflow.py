import unittest
from decimal import Decimal

from aera.collections_workflow import CollectionError, advance, reminders_due


INV = {"id": "INV-7", "balance": Decimal("120.00"), "due_on": "2026-01-31"}
SCHEDULE = (10, 30, 60)  # caller-supplied days past due for each reminder


class CollectionsTests(unittest.TestCase):
    def test_reminders_due_follow_caller_schedule(self):
        due = reminders_due(INV, as_of="2026-03-05", schedule_days=SCHEDULE)
        self.assertEqual([r["step"] for r in due], [1, 2])
        self.assertEqual(due[1]["days_past_due"], 33)

    def test_no_reminder_before_first_threshold(self):
        self.assertEqual(reminders_due(INV, "2026-02-05", SCHEDULE), [])

    def test_paid_invoice_produces_no_reminders(self):
        paid = dict(INV, balance=Decimal("0.00"))
        self.assertEqual(reminders_due(paid, "2026-12-31", SCHEDULE), [])

    def test_state_moves_forward_only_through_allowed_transitions(self):
        state = "current"
        for target in ("reminded", "escalated", "written_off"):
            state = advance(state, target)
        self.assertEqual(state, "written_off")
        with self.assertRaises(CollectionError):
            advance("written_off", "reminded")
        with self.assertRaises(CollectionError):
            advance("current", "written_off")

    def test_payment_closes_from_any_open_state(self):
        for state in ("current", "reminded", "escalated"):
            self.assertEqual(advance(state, "paid"), "paid")

    def test_unknown_state_rejected(self):
        with self.assertRaises(CollectionError):
            advance("current", "bogus")

    def test_schedule_must_be_positive_and_ascending(self):
        with self.assertRaises(CollectionError):
            reminders_due(INV, "2026-03-05", (30, 10))
        with self.assertRaises(CollectionError):
            reminders_due(INV, "2026-03-05", (0, 10))
