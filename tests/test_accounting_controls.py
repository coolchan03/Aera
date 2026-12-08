import unittest
from datetime import date

from aera.accounting_controls import CloseChecklistBook, ControlError


class AccountingControlTests(unittest.TestCase):
    def test_close_checklist_requires_all_tasks(self):
        book = CloseChecklistBook()
        item = book.create("close-1", date(2026, 12, 31), "accountant-1", ("bank", "payroll"))
        self.assertEqual(item.status, "open")
        book.complete_task("close-1", "bank")
        item = book.complete_task("close-1", "payroll")
        self.assertEqual(item.status, "complete")
        self.assertEqual([entry.status for entry in book.history], ["open", "open", "complete"])

    def test_duplicate_tasks_are_rejected(self):
        with self.assertRaises(ControlError):
            CloseChecklistBook().create("close-1", date(2026, 12, 31), "owner", ("bank", "bank"))
        with self.assertRaises(ControlError):
            CloseChecklistBook().create("close-2", date(2026, 12, 31), "owner", ("bank", " bank "))

    def test_checklist_ids_and_tasks_are_normalized_and_tasks_are_immutable(self):
        book = CloseChecklistBook()
        item = book.create(" close-1 ", date(2026, 12, 31), "owner", (" bank ",))
        with self.assertRaises(TypeError):
            item.tasks["bank"] = True
        updated = book.complete_task(" close-1 ", " bank ")
        self.assertEqual(updated.status, "complete")

    def test_finalize_locks_a_completed_checklist(self):
        book = CloseChecklistBook()
        book.create("close-1", date(2026, 12, 31), "owner", ("bank",))
        with self.assertRaises(ControlError):
            book.finalize("close-1")
        book.complete_task("close-1", "bank")
        finalized = book.finalize("close-1")
        self.assertEqual(finalized.status, "finalized")
        self.assertIs(book.finalize("close-1"), finalized)
        with self.assertRaises(ControlError):
            book.complete_task("close-1", "bank")

    def test_completing_a_task_twice_is_idempotent(self):
        book = CloseChecklistBook()
        book.create("close-1", date(2026, 12, 31), "owner", ("bank",))
        first = book.complete_task("close-1", "bank")
        second = book.complete_task("close-1", "bank")
        self.assertIs(second, first)
        self.assertEqual(len(book.history), 2)

    def test_checklists_can_retain_unique_source_evidence(self):
        book = CloseChecklistBook()
        item = book.create("close-1", date(2026, 12, 31), "owner", ("bank",),
                           source_id="close-source")
        self.assertEqual(item.source_id, "close-source")
        with self.assertRaises(ControlError):
            book.create("close-2", date(2026, 12, 31), "owner", ("bank",),
                        source_id=" close-source ")


if __name__ == "__main__":
    unittest.main()
