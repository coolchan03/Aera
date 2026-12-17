import unittest
from decimal import Decimal as D

from aera.controls import Entry, Line, plan_reclassification, ControlError


def entry(date="2026-03-10"):
    return Entry("E1", date, (Line("Office Supplies", D("50.00")), Line("Checking", D("-50.00"))))


class ReclassificationTests(unittest.TestCase):
    def test_plan_reverses_original_and_posts_replacement_with_provenance(self):
        plan = plan_reclassification(entry(), from_account="Office Supplies", to_account="Software",
                                     reversal_date="2026-03-31", approved=True, closed_through=None)
        self.assertEqual(plan.reversal.lines, (Line("Office Supplies", D("-50.00")), Line("Checking", D("50.00"))))
        self.assertEqual(plan.replacement.lines, (Line("Software", D("50.00")), Line("Checking", D("-50.00"))))
        self.assertEqual(plan.original_entry_id, "E1")

    def test_both_entries_balance(self):
        plan = plan_reclassification(entry(), "Office Supplies", "Software", "2026-03-31", True, None)
        for e in (plan.reversal, plan.replacement):
            self.assertEqual(sum((l.amount for l in e.lines), D("0")), D("0"))

    def test_requires_approval(self):
        with self.assertRaises(ControlError):
            plan_reclassification(entry(), "Office Supplies", "Software", "2026-03-31", False, None)

    def test_reversal_date_in_locked_period_is_rejected(self):
        with self.assertRaises(ControlError):
            plan_reclassification(entry(), "Office Supplies", "Software", "2026-03-31", True,
                                  closed_through="2026-03-31")

    def test_unknown_source_account_is_rejected(self):
        with self.assertRaises(ControlError):
            plan_reclassification(entry(), "Nope", "Software", "2026-03-31", True, None)

    def test_original_entry_is_not_modified(self):
        original = entry()
        plan_reclassification(original, "Office Supplies", "Software", "2026-03-31", True, None)
        self.assertEqual(original.lines[0].account, "Office Supplies")


if __name__ == "__main__":
    unittest.main()
