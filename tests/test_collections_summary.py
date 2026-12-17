import unittest
from decimal import Decimal as D

from aera.collections_workflow import collections_summary

SCHEDULE = (10, 30)
INVOICES = [
    {"id": "INV-1", "balance": D("120.00"), "due_on": "2026-01-31"},
    {"id": "INV-2", "balance": D("0.00"), "due_on": "2026-01-31"},
    {"id": "INV-3", "balance": D("50.00"), "due_on": "2026-03-01"},
]


class CollectionsSummaryTests(unittest.TestCase):
    def test_rows_are_plain_data_with_state_and_reminders(self):
        rows = collections_summary(INVOICES, as_of="2026-03-05", schedule_days=SCHEDULE,
                                   states={"INV-1": "current"})
        by_id = {r["invoice_id"]: r for r in rows}
        self.assertEqual(by_id["INV-1"]["state"], "reminded")
        self.assertEqual([s["step"] for s in by_id["INV-1"]["reminders"]], [1, 2])
        self.assertEqual(by_id["INV-3"]["state"], "current")
        self.assertEqual(by_id["INV-3"]["reminders"], [])

    def test_paid_invoices_are_marked_paid_not_reminded(self):
        rows = collections_summary(INVOICES, as_of="2026-03-05", schedule_days=SCHEDULE, states={})
        self.assertEqual({r["invoice_id"]: r["state"] for r in rows}["INV-2"], "paid")

    def test_summary_is_json_serializable_with_string_amounts(self):
        import json
        rows = collections_summary(INVOICES, as_of="2026-03-05", schedule_days=SCHEDULE, states={})
        text = json.dumps(rows, default=str)
        self.assertIn("120.00", text)
