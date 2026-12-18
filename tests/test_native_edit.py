"""Native edit and delete of posted transactions on a real GnuCash book (synthetic data).

Gated like the other native tests: a skipped run is not a passed native integration test.
"""
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import GnuCashEngine, NativeEngineError
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore
from aera.validation import validate_posting


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeEditDeleteTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-edit-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        path = Path(self.folder.name) / "Native edit.aera"
        CompanyService(self.engine).create(path, name="Native edit synthetic")
        snapshot = CompanyStore(path).read()
        self.metadata = snapshot.metadata
        self.company_id = snapshot.metadata["company_id"]
        self.payload = snapshot.native_payload
        native = self.engine.inspect(self.payload, self.metadata)
        self.book = native.book
        self.bank = next(a for a in self.book.accounts if a.account_type == "BANK" and not a.placeholder)
        incomes = [a for a in self.book.accounts if a.account_type == "INCOME" and not a.placeholder]
        self.income, self.other_income = incomes[0], incomes[1]
        self.target = self._post("125.25", "Synthetic receipt", "2026-11-30")
        self.other_id = self._post("40.00", "Synthetic other receipt", "2026-11-20")

    # -- helpers -----------------------------------------------------------------------------------------

    def _posting(self, command_id, description, posted_on, splits):
        command = PostingCommand(command_id, self.company_id, posted_on, "USD", description,
                                 tuple(SplitInput(account, amount) for account, amount in splits))
        return validate_posting(command, self.book)

    def _post(self, amount, description, posted_on):
        """Post a synthetic receipt, advance self.payload, and return the native transaction identity."""
        validated = self._posting(str(uuid4()), description, posted_on,
                                  [(self.bank.account_id, amount), (self.income.account_id, "-" + amount)])
        result = self.engine.post(self.payload, self.metadata, validated)
        self.payload = result.native_payload
        return result.transaction_id

    def _transactions(self, payload=None):
        native = self.engine.inspect(payload or self.payload, self.metadata)
        return {t["id"]: t for t in native.details["transactions"]}, native

    def _reconcile_target_bank_split(self):
        transactions, _ = self._transactions()
        split = next(s for s in transactions[self.target]["splits"] if s["account_id"] == self.bank.account_id)
        native = self.engine.reconcile(self.payload, self.metadata, account_id=self.bank.account_id,
                                       split_ids=[split["id"]], statement_date="2026-11-30",
                                       beginning="0.00", ending="125.25")
        self.payload = native.native_payload
        return split["id"]

    # -- edit --------------------------------------------------------------------------------------------

    def test_edit_changes_description_date_accounts_and_values_with_native_readback(self):
        posting = self._posting(str(uuid4()), "Corrected receipt", "2026-11-15",
                                [(self.bank.account_id, "200.00"), (self.other_income.account_id, "-200.00")])
        result = self.engine.edit_transaction(self.payload, self.metadata, self.target, posting,
                                              override_reconciled=False)
        transactions = {t["id"]: t for t in result.details["transactions"]}
        edited = transactions[self.target]
        self.assertEqual(edited["description"], "Corrected receipt")
        self.assertEqual(edited["posted_on"], "2026-11-15")
        amounts = sorted((s["account_id"], s["value"]["num"], s["value"]["denom"]) for s in edited["splits"])
        expected = sorted([(self.bank.account_id, 20000, 100), (self.other_income.account_id, -20000, 100)])
        self.assertEqual([(a, n, d) for a, n, d in amounts], expected)
        self.assertEqual(result.details["balances"][self.bank.account_id]["num"] * 100,
                         (4000 + 20000) * result.details["balances"][self.bank.account_id]["denom"])
        self.payload = result.native_payload

    def test_edit_leaves_other_transactions_unchanged(self):
        before, _ = self._transactions()
        posting = self._posting(str(uuid4()), "Corrected receipt", "2026-11-15",
                                [(self.bank.account_id, "99.99"), (self.income.account_id, "-99.99")])
        result = self.engine.edit_transaction(self.payload, self.metadata, self.target, posting,
                                              override_reconciled=False)
        after = {t["id"]: t for t in result.details["transactions"]}
        self.assertEqual(set(after), set(before))
        self.assertEqual(after[self.other_id], before[self.other_id])
        self.payload = result.native_payload

    def test_edit_rejects_an_unknown_transaction_identity(self):
        posting = self._posting(str(uuid4()), "Ghost", "2026-11-15",
                                [(self.bank.account_id, "1.00"), (self.income.account_id, "-1.00")])
        with self.assertRaises(NativeEngineError):
            self.engine.edit_transaction(self.payload, self.metadata, "f" * 32, posting,
                                         override_reconciled=False)

    def test_edit_of_a_reconciled_transaction_is_refused_without_override(self):
        self._reconcile_target_bank_split()
        posting = self._posting(str(uuid4()), "Changed after reconcile", "2026-11-30",
                                [(self.bank.account_id, "125.25"), (self.income.account_id, "-125.25")])
        with self.assertRaises(NativeEngineError):
            self.engine.edit_transaction(self.payload, self.metadata, self.target, posting,
                                         override_reconciled=False)

    def test_edit_of_a_reconciled_transaction_with_override_is_written(self):
        self._reconcile_target_bank_split()
        posting = self._posting(str(uuid4()), "Changed after reconcile", "2026-11-30",
                                [(self.bank.account_id, "125.25"), (self.income.account_id, "-125.25")])
        result = self.engine.edit_transaction(self.payload, self.metadata, self.target, posting,
                                              override_reconciled=True)
        edited = next(t for t in result.details["transactions"] if t["id"] == self.target)
        self.assertEqual(edited["description"], "Changed after reconcile")

    # -- delete ------------------------------------------------------------------------------------------

    def test_delete_removes_only_the_target_and_keeps_other_transactions(self):
        before, _ = self._transactions()
        result = self.engine.delete_transaction(self.payload, self.metadata, self.target,
                                                override_reconciled=False)
        after = {t["id"]: t for t in result.details["transactions"]}
        self.assertNotIn(self.target, after)
        self.assertEqual(set(after), set(before) - {self.target})
        self.assertEqual(after[self.other_id], before[self.other_id])
        self.assertEqual(result.details["balances"][self.bank.account_id]["num"] * 100,
                         4000 * result.details["balances"][self.bank.account_id]["denom"])
        self.payload = result.native_payload

    def test_delete_of_a_reconciled_transaction_is_refused_without_override(self):
        self._reconcile_target_bank_split()
        with self.assertRaises(NativeEngineError):
            self.engine.delete_transaction(self.payload, self.metadata, self.target, override_reconciled=False)

    def test_delete_of_a_reconciled_transaction_with_override_removes_it(self):
        self._reconcile_target_bank_split()
        result = self.engine.delete_transaction(self.payload, self.metadata, self.target,
                                                override_reconciled=True)
        self.assertNotIn(self.target, {t["id"] for t in result.details["transactions"]})

    def test_delete_rejects_an_unknown_transaction_identity(self):
        with self.assertRaises(NativeEngineError):
            self.engine.delete_transaction(self.payload, self.metadata, "e" * 32, override_reconciled=False)


if __name__ == "__main__":
    unittest.main()
