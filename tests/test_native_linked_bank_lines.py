"""A saved bank line whose posting was deleted on a real GnuCash book is a change on the reconciliation review, not
a refusal. Synthetic data only; gated like the other native tests."""
import os
from pathlib import Path
import tempfile
import unittest
from decimal import Decimal as D
from uuid import uuid4

from aera import bank_review
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.company_records import update_group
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
class NativeLinkedBankLineTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-linked-bank-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        self.service = CompanyService(self.engine)
        self.path = Path(self.folder.name) / "Native linked bank.aera"
        self.service.create(self.path, name="Native linked bank synthetic")
        self.store = CompanyStore(self.path)
        snapshot = self.store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        self.bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        self.income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
        consent = Consent("synthetic-provider", "synthetic-owner", "read-transactions")
        feed = [FeedTransaction("nb-1", "2026-03-02", D("-10.00"), "Synthetic payee"),
                FeedTransaction("nb-2", "2026-03-20", D("25.00"), "Synthetic receipt")]
        bank_review.sync_into_company(self.store, adapter=_Adapter(feed),
                                      credential=Credential("synthetic-provider", "x"), consent=consent,
                                      since="2026-01-01", bank_account_id=self.bank.account_id)

    def _post_line(self, provider_id):
        bank_review.categorise(self.store, provider_id, self.income.account_id, {self.income.account_id})
        return bank_review.post_line(self.store, self.service, provider_id, actor="synthetic-test")

    def _posting_of(self, provider_id):
        line = bank_review.read_book(self.store).line(provider_id)
        return next(p for p in read_postings(self.store) if p["command_id"] == line.command_id)

    def _bank_split_flag(self, provider_id):
        transaction_id = self._posting_of(provider_id)["native_transaction_id"]
        snapshot = self.store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        transaction = next(t for t in native.details["transactions"] if t["id"] == transaction_id)
        return next(s["reconcile"] for s in transaction["splits"] if s["account_id"] == self.bank.account_id)

    def _reconcile(self, statement_date, beginning, ending):
        preview = bank_review.reconciliation_preview(self.store, statement_date=statement_date, beginning=beginning,
                                                     ending=ending)
        return bank_review.reconcile_native(self.store, self.service, statement_date=statement_date,
                                            beginning=beginning, ending=ending, actor="synthetic-test",
                                            confirmed=preview)

    def test_deleted_posting_of_an_uncleared_line_is_listed_and_the_statement_still_ties(self):
        self._post_line("nb-1")
        self._reconcile("2026-12-31", "0.00", "-10.00")
        self.assertEqual(self._bank_split_flag("nb-1"), "y")
        self._post_line("nb-2")
        self.service.delete_transaction(self.path, command_id=str(uuid4()),
                                        transaction_id=self._posting_of("nb-2")["native_transaction_id"],
                                        reason="Synthetic removal", expected_generation=self.store.read().generation,
                                        actor="synthetic-owner", approved=True)
        result = self._reconcile("2026-12-31", "-10.00", "15.00")
        self.assertEqual(result["changed"], ["nb-2"])
        self.assertEqual(result["cleared"], 1)
        self.assertEqual(self._bank_split_flag("nb-1"), "y")

    def test_a_line_with_no_posting_and_no_recorded_change_is_still_refused(self):
        self._post_line("nb-1")
        update_group(self.store, "postings", list, lambda _old: ([], None))
        with self.assertRaises(BankReviewError) as ctx:
            self._reconcile("2026-12-31", "0.00", "-10.00")
        self.assertIn("not linked to a native transaction", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
