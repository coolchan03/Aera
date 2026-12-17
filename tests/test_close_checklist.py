import unittest

from aera.controls import ClosingChecklist, ControlError


class ChecklistTests(unittest.TestCase):
    def make(self):
        return ClosingChecklist("2026-03", ["Bank reconciled", "Accruals posted", "Review notes cleared"])

    def test_new_checklist_cannot_close(self):
        self.assertFalse(self.make().can_close())
        self.assertEqual(self.make().open_items(), ["Bank reconciled", "Accruals posted", "Review notes cleared"])

    def test_completing_all_items_allows_close(self):
        c = self.make()
        for item in list(c.open_items()):
            c = c.complete(item, by="synthetic-accountant")
        self.assertTrue(c.can_close())

    def test_completion_records_who_completed_it(self):
        c = self.make().complete("Bank reconciled", by="synthetic-accountant")
        self.assertEqual(c.completed["Bank reconciled"], "synthetic-accountant")

    def test_unknown_item_is_rejected(self):
        with self.assertRaises(ControlError):
            self.make().complete("Nope", by="x")

    def test_blank_actor_is_rejected(self):
        with self.assertRaises(ControlError):
            self.make().complete("Bank reconciled", by="")

    def test_duplicate_item_names_are_rejected(self):
        with self.assertRaises(ControlError):
            ClosingChecklist("2026-03", ["A", "A"])

    def test_original_checklist_is_not_mutated(self):
        c = self.make()
        c.complete("Bank reconciled", by="x")
        self.assertEqual(len(c.open_items()), 3)


if __name__ == "__main__":
    unittest.main()
