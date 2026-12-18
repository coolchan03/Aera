"""Service-layer edit and delete of posted transactions on a real GnuCash book, with audit entries.

Synthetic data only. Gated like the other native tests.
"""
import os
import sqlite3
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from uuid import UUID, uuid4

from aera import audit_log
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import GnuCashEngine
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore, IdempotencyConflict, PeriodLocked


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeEditServiceTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-edit-svc-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        self.service = CompanyService(self.engine)
        self.path = Path(self.folder.name) / "Native edit service.aera"
        self.service.create(self.path, name="Native edit service synthetic")
        initial = CompanyStore(self.path).read()
        native = self.engine.inspect(initial.native_payload, initial.metadata)
        self.company_id = initial.metadata["company_id"]
        self.bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        incomes = [a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder]
        self.income, self.other_income = incomes[0], incomes[1]
        self.generation = 0
        self.target = self._post("125.25", "Synthetic receipt", "2026-11-30")
        self.other = self._post("40.00", "Synthetic other receipt", "2026-11-20")

    # -- helpers -----------------------------------------------------------------------------------------

    def _post(self, amount, description, posted_on):
        command = PostingCommand(str(uuid4()), self.company_id, posted_on, "USD", description,
                                 (SplitInput(self.bank.account_id, amount),
                                  SplitInput(self.income.account_id, "-" + amount)))
        receipt = self.service.post(self.path, command, expected_generation=self.generation,
                                    actor="synthetic-test", approved=True)
        self.generation = receipt.generation
        return receipt.native_transaction_id

    def _edit(self, *, command_id=None, amount="200.00", reason="Corrected synthetic amount",
              override=False, expected_generation=None, transaction_id=None):
        receipt = self.service.edit_transaction(
            self.path, command_id=command_id or str(uuid4()), transaction_id=transaction_id or self.target,
            description="Corrected receipt", posted_on="2026-11-15",
            splits=(SplitInput(self.bank.account_id, amount), SplitInput(self.other_income.account_id, "-" + amount)),
            reason=reason, expected_generation=self.generation if expected_generation is None else expected_generation,
            actor="synthetic-test", approved=True, override_reconciled=override)
        self.generation = max(self.generation, receipt.generation)
        return receipt

    def _delete(self, *, command_id=None, reason="Synthetic duplicate", override=False, transaction_id=None):
        receipt = self.service.delete_transaction(
            self.path, command_id=command_id or str(uuid4()), transaction_id=transaction_id or self.target,
            reason=reason, expected_generation=self.generation, actor="synthetic-test", approved=True,
            override_reconciled=override)
        self.generation = max(self.generation, receipt.generation)
        return receipt

    def _reconcile_target(self):
        snapshot = CompanyStore(self.path).read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        transaction = next(t for t in native.details["transactions"] if t["id"] == self.target)
        split = next(s for s in transaction["splits"] if s["account_id"] == self.bank.account_id)
        receipt = self.service.reconcile_splits(
            self.path, command_id=str(uuid4()), account_id=self.bank.account_id, split_ids=[split["id"]],
            statement_date="2026-11-30", beginning="0.00", ending="125.25",
            expected_generation=self.generation, actor="synthetic-test", approved=True)
        self.generation = max(self.generation, receipt.generation)

    def _entries(self):
        store = CompanyStore(self.path)
        state = load_state(store)  # verifies the audit chain on reload
        return state.get("audit", [])

    # -- edit --------------------------------------------------------------------------------------------

    def test_edit_writes_native_change_and_one_audit_entry_under_the_command_id(self):
        command = str(uuid4())
        receipt = self._edit(command_id=command)
        self.assertEqual(receipt.command_id, command)
        self.assertEqual(CompanyStore(self.path).read().generation, self.generation)
        entries = self._entries()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["command_id"], command)
        self.assertEqual(entry["action"], "edit")
        self.assertEqual(entry["transaction_id"], self.target)
        self.assertEqual(entry["reason"], "Corrected synthetic amount")
        self.assertFalse(entry["reconciled_touched"])
        self.assertEqual(entry["before"]["posted_on"], "2026-11-30")
        self.assertEqual(entry["before"]["description"], "Synthetic receipt")
        self.assertEqual(sorted(s["value"] for s in entry["before"]["splits"]), ["-125.25", "125.25"])
        self.assertEqual(entry["after"]["posted_on"], "2026-11-15")
        self.assertEqual(entry["after"]["description"], "Corrected receipt")
        self.assertEqual(sorted(s["value"] for s in entry["after"]["splits"]), ["-200.00", "200.00"])
        self.assertTrue(entry["timestamp"].endswith("+00:00"))

    def test_native_readback_after_edit_shows_the_new_state_and_other_transactions_unchanged(self):
        snapshot_before = CompanyStore(self.path).read()
        before = self.engine.inspect(snapshot_before.native_payload, snapshot_before.metadata)
        self._edit()
        after = self.engine.inspect(CompanyStore(self.path).read().native_payload, snapshot_before.metadata)
        transactions = {t["id"]: t for t in after.details["transactions"]}
        self.assertEqual(transactions[self.target]["description"], "Corrected receipt")
        self.assertEqual(transactions[self.target]["posted_on"], "2026-11-15")
        old_other = next(t for t in before.details["transactions"] if t["id"] == self.other)
        self.assertEqual(transactions[self.other], old_other)

    def test_retry_with_the_same_command_id_creates_no_second_audit_entry(self):
        command = str(uuid4())
        first = self._edit(command_id=command)
        payload_hash = CompanyStore(self.path).read().payload_hash
        again = self.service.edit_transaction(
            self.path, command_id=command, transaction_id=self.target, description="Corrected receipt",
            posted_on="2026-11-15",
            splits=(SplitInput(self.bank.account_id, "200.00"), SplitInput(self.other_income.account_id, "-200.00")),
            reason="Corrected synthetic amount", expected_generation=self.generation,
            actor="synthetic-test", approved=True)
        self.assertEqual(again, first)
        self.assertEqual(len(self._entries()), 1)
        self.assertEqual(CompanyStore(self.path).read().payload_hash, payload_hash)

    def test_same_command_id_with_changed_content_is_a_conflict(self):
        command = str(uuid4())
        self._edit(command_id=command)
        with self.assertRaises(IdempotencyConflict):
            self._edit(command_id=command, amount="300.00")
        self.assertEqual(len(self._entries()), 1)

    def test_edit_requires_a_nonempty_reason_and_writes_nothing_without_one(self):
        payload_hash = CompanyStore(self.path).read().payload_hash
        with self.assertRaises(ValueError):
            self._edit(reason="   ")
        self.assertEqual(CompanyStore(self.path).read().payload_hash, payload_hash)
        self.assertEqual(self._entries(), [])

    def test_edit_requires_approval(self):
        with self.assertRaises(PermissionError):
            self.service.edit_transaction(
                self.path, command_id=str(uuid4()), transaction_id=self.target, description="x",
                posted_on="2026-11-15",
                splits=(SplitInput(self.bank.account_id, "1.00"), SplitInput(self.other_income.account_id, "-1.00")),
                reason="Synthetic", expected_generation=self.generation, actor="synthetic-test", approved=False)

    def test_edit_into_a_closed_period_is_refused(self):
        self.generation = CompanyStore(self.path).close_period(
            date(2026, 11, 25), actor="synthetic-test", expected_generation=self.generation)
        payload_hash = CompanyStore(self.path).read().payload_hash
        with self.assertRaises(PeriodLocked):
            self._edit(transaction_id=self.other)
        self.assertEqual(CompanyStore(self.path).read().payload_hash, payload_hash)

    # -- reconciled transactions -------------------------------------------------------------------------

    def test_edit_of_reconciled_transaction_is_refused_without_override_and_nothing_is_written(self):
        self._reconcile_target()
        payload_hash = CompanyStore(self.path).read().payload_hash
        with self.assertRaises(ValueError):
            self._edit()
        self.assertEqual(CompanyStore(self.path).read().payload_hash, payload_hash)
        self.assertEqual(self._entries(), [])

    def test_edit_of_reconciled_transaction_with_override_is_audited_as_touching_a_reconciled_split(self):
        self._reconcile_target()
        self._edit(override=True)
        entry = self._entries()[0]
        self.assertTrue(entry["reconciled_touched"])
        self.assertEqual(entry["action"], "edit")

    # -- delete ------------------------------------------------------------------------------------------

    def test_delete_writes_native_removal_and_audit_entry_with_empty_after(self):
        command = str(uuid4())
        receipt = self._delete(command_id=command, reason="Synthetic duplicate")
        self.assertEqual(receipt.command_id, command)
        snapshot = CompanyStore(self.path).read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        self.assertNotIn(self.target, {t["id"] for t in native.details["transactions"]})
        self.assertIn(self.other, {t["id"] for t in native.details["transactions"]})
        entries = self._entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["action"], "delete")
        self.assertEqual(entries[0]["command_id"], command)
        self.assertEqual(entries[0]["after"], {})
        self.assertEqual(entries[0]["before"]["description"], "Synthetic receipt")
        self.assertFalse(entries[0]["reconciled_touched"])

    def test_delete_retry_returns_the_receipt_and_adds_no_entry(self):
        command = str(uuid4())
        first = self._delete(command_id=command)
        payload_hash = CompanyStore(self.path).read().payload_hash
        again = self.service.delete_transaction(
            self.path, command_id=command, transaction_id=self.target, reason="Synthetic duplicate",
            expected_generation=self.generation, actor="synthetic-test", approved=True)
        self.assertEqual(again, first)
        self.assertEqual(len(self._entries()), 1)
        self.assertEqual(CompanyStore(self.path).read().payload_hash, payload_hash)

    def test_delete_of_reconciled_transaction_is_refused_without_override(self):
        self._reconcile_target()
        payload_hash = CompanyStore(self.path).read().payload_hash
        with self.assertRaises(ValueError):
            self._delete()
        self.assertEqual(CompanyStore(self.path).read().payload_hash, payload_hash)
        self.assertEqual(self._entries(), [])

    def test_delete_of_reconciled_transaction_with_override_is_audited(self):
        self._reconcile_target()
        self._delete(override=True)
        entry = self._entries()[0]
        self.assertEqual(entry["action"], "delete")
        self.assertTrue(entry["reconciled_touched"])

    # -- ordering ----------------------------------------------------------------------------------------

    def test_forced_audit_failure_does_not_report_the_change_as_complete(self):
        before = CompanyStore(self.path).read()
        command = str(uuid4())
        with mock.patch.object(audit_log, "append_entry", side_effect=OSError("forced audit failure")):
            with self.assertRaises(OSError):
                self._edit(command_id=command)
        after = CompanyStore(self.path).read()
        self.assertEqual(after.generation, before.generation)
        self.assertEqual(after.payload_hash, before.payload_hash)
        self.assertFalse(self._receipt_exists(command))
        with mock.patch.object(audit_log, "append_entry", side_effect=OSError("forced audit failure")):
            with self.assertRaises(OSError):
                self._delete(command_id=command)
        self.assertEqual(CompanyStore(self.path).read().payload_hash, before.payload_hash)
        # A retry once the audit path works performs the change exactly once.
        self._edit(command_id=command)
        self.assertEqual(len(self._entries()), 1)

    def _receipt_exists(self, command):
        connection = sqlite3.connect(self.path)
        try:
            return connection.execute("SELECT 1 FROM receipts WHERE command_id=?",
                                      (str(UUID(command)),)).fetchone() is not None
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
