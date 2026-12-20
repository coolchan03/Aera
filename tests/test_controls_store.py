"""Persisted M09 controls: workpapers, dimension versions, closing checklist, batches,
reclassifications and adjusting entries through the common posting boundary (test double)."""
import tempfile
import unittest
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from aera import controls_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import NativeResult
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore


class ThreeAccountEngine:
    BANK = "a" * 32
    INCOME = "b" * 32
    EXPENSE = "c" * 32

    @staticmethod
    def view(metadata):
        company = metadata["company_id"]
        return BookView(company, "USD", 100, (
            AccountView(ThreeAccountEngine.BANK, company, "USD", 100, "BANK"),
            AccountView(ThreeAccountEngine.INCOME, company, "USD", 100, "INCOME"),
            AccountView(ThreeAccountEngine.EXPENSE, company, "USD", 100, "EXPENSE")))

    def create(self, profile, template):
        return NativeResult(b"TEST-DOUBLE", self.view(asdict(profile)))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.view(metadata))

    def post(self, payload, metadata, posting):
        return NativeResult(b"POSTED-" + posting.command_id.encode("ascii"),
                            self.view(metadata), uuid4().hex)


def _cmd(label):
    return str(uuid5(NAMESPACE_URL, "controls-test|" + label))


class ControlsStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic.aera"
        self.service = CompanyService(ThreeAccountEngine())
        self.service.create(self.path, name="Synthetic Controls")
        self.store = CompanyStore(self.path)
        self.company = self.store.read().metadata["company_id"]

    def _post_initial(self, amount=D("50.00")):
        command = PostingCommand(_cmd("initial"), self.company, "2026-03-01", "USD",
                                 "Synthetic expense", (SplitInput(ThreeAccountEngine.EXPENSE, str(amount)),
                                                       SplitInput(ThreeAccountEngine.BANK, "-" + str(amount))))
        post_and_record(self.service, self.path, command, actor="synthetic-test")
        return command

    def test_post_batch_twice_then_reverse_is_idempotent(self):
        entries = [
            {"id": "e1", "posted_on": "2026-03-02", "description": "Receipt",
             "splits": [(ThreeAccountEngine.BANK, D("10.00")), (ThreeAccountEngine.INCOME, D("-10.00"))]},
            {"id": "e2", "posted_on": "2026-03-03", "description": "Expense",
             "splits": [(ThreeAccountEngine.EXPENSE, D("3.00")), (ThreeAccountEngine.BANK, D("-3.00"))]},
        ]
        first = controls_store.post_batch(self.store, self.service, "BATCH-1", entries, actor="staff")
        self.assertEqual((first["status"], first["posted"]), ("posted", 2))
        self.assertEqual(len(read_postings(self.store)), 2)
        again = controls_store.post_batch(self.store, self.service, "BATCH-1", entries, actor="staff")
        self.assertEqual(again, first)
        self.assertEqual(len(read_postings(self.store)), 2)
        reversed_result = controls_store.reverse_posted_batch(
            self.store, self.service, "BATCH-1", "2026-04-01", "wrong batch", actor="reviewer")
        self.assertEqual(reversed_result["status"], "reversed")
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 4)
        self.assertIn("wrong batch", postings[-1]["description"])
        self.assertIn(first["command_ids"][0], postings[-2]["description"])
        repeated = controls_store.reverse_posted_batch(
            self.store, self.service, "BATCH-1", "2026-04-01", "wrong batch", actor="reviewer")
        self.assertEqual(repeated, reversed_result)
        self.assertEqual(len(read_postings(self.store)), 4)

    def test_bad_batch_is_refused_before_any_posting_and_changed_retry_refused(self):
        bad = [{"id": "e1", "posted_on": "2026-03-02",
                "splits": [(ThreeAccountEngine.BANK, D("1.00")), ("f" * 32, D("-1.00"))]}]
        with self.assertRaises(controls_store.ControlStoreError):
            controls_store.post_batch(self.store, self.service, "BATCH-BAD", bad, actor="staff")
        self.assertEqual(read_postings(self.store), [])
        good = [{"id": "e1", "posted_on": "2026-03-02",
                 "splits": [(ThreeAccountEngine.BANK, D("1.00")), (ThreeAccountEngine.INCOME, D("-1.00"))]}]
        controls_store.post_batch(self.store, self.service, "BATCH-2", good, actor="staff")
        other = [{"id": "e1", "posted_on": "2026-03-02",
                  "splits": [(ThreeAccountEngine.BANK, D("2.00")), (ThreeAccountEngine.INCOME, D("-2.00"))]}]
        with self.assertRaises(controls_store.ControlStoreError):
            controls_store.post_batch(self.store, self.service, "BATCH-2", other, actor="staff")
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_reclassification_posts_reversal_and_replacement_and_saves_history(self):
        original = self._post_initial()
        record = controls_store.post_reclassification(
            self.store, self.service, original.command_id, ThreeAccountEngine.EXPENSE,
            ThreeAccountEngine.INCOME, "2026-03-31", "Correct classification",
            approved=True, actor="reviewer")
        self.assertEqual(record["reversal_native_transaction_id"],
                         record["reversal_native_transaction_id"])
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 3)
        reversal = postings[-2]
        replacement = postings[-1]
        self.assertEqual(reversal["splits"], [[ThreeAccountEngine.EXPENSE, "-50.00"],
                                              [ThreeAccountEngine.BANK, "50.00"]])
        self.assertEqual(replacement["splits"], [[ThreeAccountEngine.INCOME, "50.00"],
                                                 [ThreeAccountEngine.BANK, "-50.00"]])
        saved = load_state(self.store)["control_records"]["reclassifications"]
        self.assertEqual(saved[-1]["entry_id"], original.command_id)
        with self.assertRaises(controls_store.ControlStoreError):
            controls_store.post_reclassification(
                self.store, self.service, original.command_id, ThreeAccountEngine.EXPENSE,
                ThreeAccountEngine.INCOME, "2026-03-31", "No approval",
                approved=False, actor="reviewer")

    def test_adjusting_entry_and_reversal_post_and_save(self):
        record = controls_store.post_adjusting_entry(
            self.store, self.service, "AJE-1",
            [(ThreeAccountEngine.EXPENSE, "20.00"), (ThreeAccountEngine.BANK, "-20.00")],
            "Accrue synthetic cost", "alice", "bob", "2026-03-15")
        self.assertEqual(record["status"], "posted")
        self.assertTrue(record["native_transaction_id"])
        self.assertEqual(len(read_postings(self.store)), 1)
        reversed_record = controls_store.post_adjusting_reversal(
            self.store, self.service, "AJE-1", "2026-03-20", actor="bob", reason="no longer needed")
        self.assertEqual(reversed_record["status"], "reversed")
        self.assertEqual(read_postings(self.store)[-1]["splits"],
                         [[ThreeAccountEngine.EXPENSE, "-20.00"], [ThreeAccountEngine.BANK, "20.00"]])
        with self.assertRaises(controls_store.ControlStoreError):
            controls_store.post_adjusting_reversal(
                self.store, self.service, "AJE-1", "2026-03-21", actor="bob", reason="again")
        with self.assertRaises(controls_store.ControlStoreError):
            controls_store.post_adjusting_entry(
                self.store, self.service, "AJE-2",
                [(ThreeAccountEngine.EXPENSE, "1.00"), (ThreeAccountEngine.BANK, "-1.00")],
                "Self approval", "alice", "alice", "2026-03-15")

    def test_workpapers_and_dimensions_persist_across_reopen(self):
        note = controls_store.add_workpaper_note(self.store, "wp-1", "preparer", "Check accrual")
        controls_store.save_dimension_version(self.store, "acct-1", "department", "Ops", "2025-01-01")
        controls_store.save_dimension_version(self.store, "acct-1", "department", "Finance", "2026-07-01")
        reopened = CompanyStore(self.path)
        self.assertEqual(controls_store.workpaper_notes(reopened, "wp-1")[0].text, "Check accrual")
        self.assertEqual(controls_store.dimension_value_on(reopened, "acct-1", "department", "2026-06-30"),
                         "Ops")
        self.assertEqual(controls_store.dimension_value_on(reopened, "acct-1", "department", "2026-07-01"),
                         "Finance")
        controls_store.resolve_workpaper_note(reopened, note.note_id, "reviewer")
        self.assertTrue(controls_store.workpaper_notes(CompanyStore(self.path), "wp-1")[0].resolved)

    def test_closing_checklist_gates_period_close(self):
        controls_store.save_checklist(self.store, "2026-03", ["Bank reconciled", "Accruals posted"])
        with self.assertRaises(controls_store.ControlStoreError) as raised:
            controls_store.close_period_with_checklist(
                self.store, "2026-03-31", actor="owner", expected_generation=0)
        self.assertIn("Open closing checklist items", str(raised.exception))
        self.assertIsNone(CompanyStore(self.path).read().closed_through)
        controls_store.complete_checklist_item(self.store, "2026-03", "Bank reconciled", "accountant")
        controls_store.complete_checklist_item(self.store, "2026-03", "Accruals posted", "accountant")
        generation = controls_store.close_period_with_checklist(
            self.store, "2026-03-31", actor="owner", expected_generation=0)
        self.assertEqual(generation, 1)
        self.assertEqual(CompanyStore(self.path).read().closed_through, date(2026, 3, 31))
        self.assertTrue(controls_store.get_checklist(CompanyStore(self.path), "2026-03").can_close())


if __name__ == "__main__":
    unittest.main()
