"""A second request for the same statement with the same cleared lines returns the earlier receipt. It is not
refused for "no cleared lines" (those lines are cleared already). Synthetic data; the ledger is a controlled
test double that supports posting and the native reconcile flag."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import bank_review
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import NativeResult
from aera.feeds import Consent, Credential, FeedTransaction
from aera.reconciliation import ReconciliationHistory
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from tests.test_linked_document_edits import FakeLedger

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = list(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


class ReplayLedger(FakeLedger):
    """Adds posting and the native reconcile flag to the controlled double."""

    def post(self, payload, metadata, posting):
        rows = self._load(payload)
        transaction_id = uuid4().hex
        rows.append({"id": transaction_id, "posted_on": posting.posted_on.isoformat(),
                     "description": posting.description, "splits": [
                         {"id": uuid4().hex, "account_id": s.account_id, "value": {"num": s.value_minor, "denom": 100},
                          "memo": s.memo, "reconcile": "n", "reconciled_at": ""} for s in posting.splits]})
        return NativeResult(self._bytes(rows), self.view(metadata), transaction_id, details={"transactions": rows})

    def reconcile(self, payload, metadata, *, account_id, split_ids, statement_date, beginning, ending):
        rows = self._load(payload)
        for transaction in rows:
            for split in transaction["splits"]:
                if split["id"] in split_ids:
                    split["reconcile"] = "y"
                    split["reconciled_at"] = statement_date + "T00:00:00Z"
        return NativeResult(self._bytes(rows), self.view(metadata), details={"transactions": rows})


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.engine = ReplayLedger()
        self.service = CompanyService(self.engine)
        self.service.create(self.path, name="Synthetic Retry")
        self.store = CompanyStore(self.path)
        bank_review.sync_into_company(self.store, adapter=FakeAdapter([FeedTransaction("p1", "2026-03-02", D("-10.00"),
                                                                                    "Synthetic")]),
                                      credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)
        bank_review.categorise(self.store, "p1", INCOME, {INCOME})
        bank_review.post_line(self.store, self.service, "p1", actor="test")

    def _native(self, ending="90.00", confirmed=None):
        return bank_review.reconcile_native(self.store, self.service, statement_date="2026-03-31",
                                            beginning="100.00", ending=ending, actor="test", audit_entries=[],
                                            confirmed=confirmed)

    def _preview(self, ending="90.00"):
        return bank_review.reconciliation_preview(self.store, statement_date="2026-03-31", beginning="100.00",
                                                  ending=ending, audit_entries=[])

    def test_native_retry_of_the_same_statement_returns_the_earlier_receipt(self):
        first = self._native(confirmed=self._preview())
        generation = self.store.read().generation
        again = self._native()   # same statement, same cleared line: not "no cleared lines"
        self.assertEqual(again["generation"], first["generation"])
        self.assertEqual(again["cleared"], 1)
        self.assertEqual(self.store.read().generation, generation)
        self.assertEqual(len(load_state(self.store)["reconciliation"].records(BANK)), 1)

    def test_native_retry_with_a_different_ending_is_not_a_replay(self):
        self._native(confirmed=self._preview())
        with self.assertRaises(BankReviewError) as ctx:
            self._native(ending="85.00")
        self.assertIn("No cleared lines", str(ctx.exception))

    def test_controlled_retry_returns_the_saved_record_and_adds_nothing(self):
        first = bank_review.reconcile_account(self.store, "2026-03-31", "100.00", "90.00", audit_entries=[],
                                              confirmed=self._preview())
        again = bank_review.reconcile_account(self.store, "2026-03-31", "100.00", "90.00", audit_entries=[],
                                              confirmed=None)
        self.assertEqual(again.sequence, first.sequence)
        self.assertEqual(len(load_state(self.store)["reconciliation"].records(BANK)), 1)

    def test_earlier_reconciliation_needs_the_same_statement_and_cleared_lines(self):
        self.assertIsNone(bank_review.earlier_reconciliation(self.store, "2026-03-31", "100.00", "90.00"))
        bank_review.reconcile_account(self.store, "2026-03-31", "100.00", "90.00", audit_entries=[],
                                      confirmed=self._preview())
        self.assertIsNotNone(bank_review.earlier_reconciliation(self.store, "2026-03-31", "100.00", "90.00"))
        self.assertIsNone(bank_review.earlier_reconciliation(self.store, "2026-03-31", "100.00", "91.00"))
        self.assertIsNone(bank_review.earlier_reconciliation(self.store, "2026-03-30", "100.00", "90.00"))
        self.assertIsNone(bank_review.earlier_reconciliation(self.store, "2026-03-31", "99.00", "90.00"))


if __name__ == "__main__":
    unittest.main()
