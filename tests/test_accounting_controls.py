import unittest
from datetime import date

from aera.accounting_controls import (BatchReview, BatchReviewBook, CloseChecklist,
                                      CloseChecklistBook, ControlError)


class AccountingControlTests(unittest.TestCase):
    def test_batch_review_requires_balanced_entries_and_approval(self):
        book = BatchReviewBook()
        batch = book.create(
            "batch-1", "reclassification",
            ({"account_id": "expense", "amount": "10.00", "memo": "move"},
             {"account_id": "asset", "amount": "-10.00", "memo": "move"}),
            source_id="batch-source")
        self.assertEqual(batch.status, "draft")
        approved = book.approve("batch-1", "reviewer")
        self.assertEqual(approved.status, "approved")
        self.assertEqual(approved.approved_by, "reviewer")
        command = book.as_posting_command(
            "batch-1", command_id="command-1", company_id="company-1",
            posted_on="2026-12-31", currency="USD", description="Batch reclass")
        self.assertEqual(command.splits[0].account_id, "expense")
        self.assertEqual(command.splits[1].value, "-10.00")
        with self.assertRaises(ControlError):
            book.create("bad", "journal", ({"account_id": "cash", "amount": "1.00", "memo": "unbalanced"},))
        with self.assertRaises(ControlError):
            book.create("blank-memo", "journal",
                        ({"account_id": "cash", "amount": "1.00", "memo": " "},
                         {"account_id": "income", "amount": "-1.00", "memo": "ok"}))

        draft_book = BatchReviewBook()
        draft_book.create("draft", "journal",
                          ({"account_id": "a", "amount": "1.00", "memo": "x"},
                           {"account_id": "b", "amount": "-1.00", "memo": "x"}))
        with self.assertRaises(ControlError):
            draft_book.as_posting_command(
                "draft", command_id="command-2", company_id="company-1",
                posted_on="2026-12-31", currency="USD", description="Draft")

    def test_direct_control_records_freeze_nested_state(self):
        entries = [{"account_id": "cash", "amount": "1.00", "memo": "x"}]
        tasks = {"bank": False}
        batch = BatchReview("batch", "journal", entries, "draft")
        checklist = CloseChecklist("close", date(2026, 12, 31), "owner", tasks, "open")
        entries[0]["memo"] = "tampered"
        tasks["bank"] = True
        self.assertEqual(batch.entries[0]["memo"], "x")
        self.assertFalse(checklist.tasks["bank"])
        with self.assertRaises(TypeError):
            checklist.tasks["bank"] = True

    def test_batch_review_rejects_changes_after_approval_and_retains_reversal(self):
        book = BatchReviewBook()
        book.create("batch-1", "adjustment",
                    ({"account_id": "a", "amount": "1.00", "memo": "x"},
                     {"account_id": "b", "amount": "-1.00", "memo": "x"}))
        book.approve("batch-1", "reviewer")
        with self.assertRaises(ControlError):
            book.reject("batch-1", "reviewer")
        reversal = book.reverse("batch-1", "reviewer", "reverse-source")
        self.assertEqual(reversal.status, "reversed")
        self.assertEqual(book.history[-1].status, "reversed")

    def test_rejected_batch_retains_reviewer_attribution(self):
        book = BatchReviewBook()
        book.create("batch-1", "journal",
                    ({"account_id": "a", "amount": "1.00", "memo": "x"},
                     {"account_id": "b", "amount": "-1.00", "memo": "x"}))
        rejected = book.reject("batch-1", " reviewer ")
        self.assertEqual(rejected.status, "rejected")
        self.assertEqual(rejected.rejected_by, "reviewer")
        self.assertIsNone(rejected.approved_by)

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
