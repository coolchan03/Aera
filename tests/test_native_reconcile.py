"""Native reconciliation write on a real GnuCash book (synthetic data). Gated like the other native tests."""
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore, IdempotencyConflict


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeReconcileTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-recn-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        self.service = CompanyService(self.engine)
        self.path = Path(self.folder.name) / "Native reconcile.aera"
        self.service.create(self.path, name="Native reconcile synthetic")
        initial = CompanyStore(self.path).read()
        native = self.engine.inspect(initial.native_payload, initial.metadata)
        self.company_id = initial.metadata["company_id"]
        self.bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        self.income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
        self.generation = 0
        self.receipt_id = self._post("125.25")

    def _post(self, amount):
        command = PostingCommand(str(uuid4()), self.company_id, "2026-11-30", "USD", "Native reconcile receipt",
                                 (SplitInput(self.bank.account_id, amount),
                                  SplitInput(self.income.account_id, "-" + amount)))
        result = self.service.post(self.path, command, expected_generation=self.generation,
                                   actor="synthetic-test", approved=True)
        self.generation += 1
        return result.native_transaction_id

    def _bank_split(self, transaction_id):
        snapshot = CompanyStore(self.path).read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        transaction = next(t for t in native.details["transactions"] if t["id"] == transaction_id)
        return next(s for s in transaction["splits"] if s["account_id"] == self.bank.account_id), native

    def _reconcile(self, split_ids, ending="125.25", beginning="0.00", command_id=None, date="2026-11-30"):
        receipt = self.service.reconcile_splits(
            self.path, command_id=command_id or str(uuid4()), account_id=self.bank.account_id,
            split_ids=split_ids, statement_date=date, beginning=beginning, ending=ending,
            expected_generation=self.generation, actor="synthetic-test", approved=True)
        self.generation = max(self.generation, receipt.generation)
        return receipt

    def test_reconcile_sets_flag_and_date_on_the_cleared_split_only(self):
        split, _ = self._bank_split(self.receipt_id)
        self.assertEqual(split["reconcile"], "n")
        before = CompanyStore(self.path).read()
        self._reconcile([split["id"]])
        after_store = CompanyStore(self.path).read()
        self.assertEqual(after_store.generation, before.generation + 1)
        marked, native = self._bank_split(self.receipt_id)
        self.assertEqual(marked["reconcile"], "y")
        self.assertTrue(marked["reconciled_at"].startswith("2026-11-30"), marked["reconciled_at"])
        other = next(s for t in native.details["transactions"] if t["id"] == self.receipt_id
                     for s in t["splits"] if s["account_id"] == self.income.account_id)
        self.assertEqual(other["reconcile"], "n")
        self.assertEqual(native.details["balances"][self.bank.account_id]["num"] * 100,
                         12525 * native.details["balances"][self.bank.account_id]["denom"])

    def test_same_command_id_returns_the_existing_receipt_without_a_second_write(self):
        split, _ = self._bank_split(self.receipt_id)
        command = str(uuid4())
        first = self._reconcile([split["id"]], command_id=command)
        generation_after = CompanyStore(self.path).read().generation
        again = self._reconcile([split["id"]], command_id=command)
        self.assertEqual(again, first)
        self.assertEqual(CompanyStore(self.path).read().generation, generation_after)

    def test_same_command_id_with_changed_content_is_a_conflict(self):
        split, _ = self._bank_split(self.receipt_id)
        command = str(uuid4())
        self._reconcile([split["id"]], command_id=command)
        with self.assertRaises(IdempotencyConflict):
            self._reconcile([split["id"]], ending="1.00", command_id=command)

    def test_unbalanced_statement_is_refused_and_nothing_is_written(self):
        split, _ = self._bank_split(self.receipt_id)
        before = CompanyStore(self.path).read()
        with self.assertRaises(ValueError):
            self._reconcile([split["id"]], ending="125.26")
        after = CompanyStore(self.path).read()
        self.assertEqual(after.payload_hash, before.payload_hash)
        self.assertEqual(after.generation, before.generation)
        marked, _ = self._bank_split(self.receipt_id)
        self.assertEqual(marked["reconcile"], "n")

    def test_split_of_another_account_and_unknown_split_are_refused(self):
        with self.assertRaises(ValueError):
            self._reconcile(["0" * 32])
        with self.assertRaises(ValueError):
            self._reconcile([])

    def test_reconciled_split_cannot_move_to_another_statement_date(self):
        split, _ = self._bank_split(self.receipt_id)
        self._reconcile([split["id"]])
        before = CompanyStore(self.path).read()
        with self.assertRaises(ValueError):
            self.service.reconcile_splits(
                self.path, command_id=str(uuid4()), account_id=self.bank.account_id, split_ids=[split["id"]],
                statement_date="2026-12-31", beginning="0.00", ending="125.25",
                expected_generation=self.generation, actor="synthetic-test", approved=True)
        self.assertEqual(CompanyStore(self.path).read().payload_hash, before.payload_hash)

    def test_reconcile_requires_approval(self):
        split, _ = self._bank_split(self.receipt_id)
        with self.assertRaises(PermissionError):
            self.service.reconcile_splits(
                self.path, command_id=str(uuid4()), account_id=self.bank.account_id, split_ids=[split["id"]],
                statement_date="2026-11-30", beginning="0.00", ending="125.25",
                expected_generation=self.generation, actor="synthetic-test", approved=False)
