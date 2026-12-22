"""A posting that touched a reconciled split is changed on a real GnuCash book, and the next reconciliation
lists it as a reconciled change that moves the beginning balance. Synthetic data only; gated like the other
native tests."""
import os
from pathlib import Path
import tempfile
import unittest
from decimal import Decimal as D
from uuid import uuid4

from aera import bank_review
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.feeds import Consent, Credential, FeedTransaction
from aera.postings import read_postings
from aera.storage import CompanyStore


class _Adapter:
    def __init__(self, transactions):
        self.transactions = transactions

    def fetch(self, credential, since):
        return list(self.transactions)


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeReconciledPostingChangeTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-reconciled-change-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        self.service = CompanyService(self.engine)
        self.path = Path(self.folder.name) / "Native reconciled change.aera"
        self.service.create(self.path, name="Native reconciled change synthetic")
        self.store = CompanyStore(self.path)
        snapshot = self.store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        self.bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        self.income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
        consent = Consent("synthetic-provider", "synthetic-owner", "read-transactions")
        feed = [FeedTransaction("nr-1", "2026-03-02", D("-10.00"), "Synthetic payee")]
        bank_review.sync_into_company(self.store, adapter=_Adapter(feed),
                                      credential=Credential("synthetic-provider", "x"), consent=consent,
                                      since="2026-01-01", bank_account_id=self.bank.account_id)

    def _post_line(self, provider_id):
        bank_review.categorise(self.store, provider_id, self.income.account_id, {self.income.account_id})
        return bank_review.post_line(self.store, self.service, provider_id, actor="synthetic-test")

    def _posting_of(self, provider_id):
        line = bank_review.read_book(self.store).line(provider_id)
        return next(p for p in read_postings(self.store) if p["command_id"] == line.command_id)

    def _reconcile(self, statement_date, beginning, ending):
        preview = bank_review.reconciliation_preview(self.store, statement_date=statement_date, beginning=beginning,
                                                     ending=ending)
        return bank_review.reconcile_native(self.store, self.service, statement_date=statement_date,
                                            beginning=beginning, ending=ending, actor="synthetic-test",
                                            confirmed=preview)

    def test_reconciled_posting_changed_moves_the_beginning_balance(self):
        self._post_line("nr-1")
        self._reconcile("2026-12-31", "0.00", "-10.00")
        posting = self._posting_of("nr-1")
        self.service.delete_transaction(self.path, command_id=str(uuid4()),
                                        transaction_id=posting["native_transaction_id"], reason="Synthetic correction",
                                        expected_generation=self.store.read().generation, actor="synthetic-owner",
                                        approved=True, override_reconciled=True)
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-12-31", beginning="-10.00",
                                                     ending="0.00")
        self.assertEqual(preview.balance.adjustment, D("10.00"))
        self.assertEqual(preview.balance.adjusted, D("0.00"))
        self.assertTrue(preview.balanced)
        text = "\n".join(bank_review.review_text(preview))
        self.assertIn("beginning balance differs from the last reconciliation", text)
        self.assertIn("(reconciled split)", text)


if __name__ == "__main__":
    unittest.main()
