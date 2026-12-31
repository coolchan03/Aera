"""Banking reconcile on a real GnuCash book: feed lines posted natively, then the cleared lines' splits are
marked reconciled. Synthetic data only; gated like the other native tests."""
import os
from pathlib import Path
import tempfile
import unittest
from decimal import Decimal as D

from aera import bank_review
from aera.bank_review import BankReviewError
from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.feeds import Consent, Credential, FeedTransaction
from aera.storage import CompanyStore


class _Adapter:
    def __init__(self, transactions):
        self.transactions = transactions

    def fetch(self, credential, since):
        return list(self.transactions)


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeBankReconcileTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-bank-recn-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        self.service = CompanyService(self.engine)
        self.path = Path(self.folder.name) / "Native bank reconcile.aera"
        self.service.create(self.path, name="Native bank reconcile synthetic")
        self.store = CompanyStore(self.path)
        snapshot = self.store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        self.bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        self.income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
        consent = Consent("synthetic-provider", "synthetic-owner", "read-transactions")
        feed = [FeedTransaction("nb-1", "2026-03-02", D("-10.00"), "Synthetic payee"),
                FeedTransaction("nb-2", "2026-03-20", D("25.00"), "Synthetic receipt")]
        bank_review.sync_into_company(self.store, adapter=_Adapter(feed), credential=Credential("synthetic-provider", "x"),
                                      consent=consent, since="2026-01-01", bank_account_id=self.bank.account_id)

    def _post_line(self, provider_id, category):
        bank_review.categorise(self.store, provider_id, category, {self.income.account_id, category})
        return bank_review.post_line(self.store, self.service, provider_id, actor="synthetic-test")

    def _bank_split_flag(self, provider_id):
        line = bank_review.read_book(self.store).line(provider_id)
        from aera.postings import read_postings
        entry = next(p for p in read_postings(self.store) if p["command_id"] == line.command_id)
        snapshot = self.store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        transaction = next(t for t in native.details["transactions"] if t["id"] == entry["native_transaction_id"])
        return next(s["reconcile"] for s in transaction["splits"] if s["account_id"] == self.bank.account_id)

    def _native(self, *, statement_date, beginning, ending, actor):
        """Show the preview, then confirm it. The synthetic company has no audit history."""
        preview = bank_review.reconciliation_preview(self.store, statement_date=statement_date, beginning=beginning,
                                                     ending=ending, audit_entries=[])
        return bank_review.reconcile_native(self.store, self.service, statement_date=statement_date,
                                            beginning=beginning, ending=ending, actor=actor,
                                            audit_entries=[], confirmed=preview)

    def test_undo_clears_the_native_marks_and_the_statement_can_be_redone(self):
        self._post_line("nb-1", self.income.account_id)
        self._native(statement_date="2026-03-31", beginning="0.00", ending="-10.00", actor="synthetic-test")
        bank_review.undo_reconciliation(self.store, self.service, actor="synthetic-test")
        self.assertEqual(self._bank_split_flag("nb-1"), "n")
        self._native(statement_date="2026-03-31", beginning="0.00", ending="-10.00", actor="synthetic-test")
        self.assertEqual(self._bank_split_flag("nb-1"), "y")

    def test_cleared_native_lines_are_marked_and_a_retry_adds_nothing(self):
        self._post_line("nb-1", self.income.account_id)
        result = self._native(statement_date="2026-03-31",
                                              beginning="0.00", ending="-10.00", actor="synthetic-test")
        self.assertEqual(result["cleared"], 1)
        self.assertEqual(self._bank_split_flag("nb-1"), "y")
        before = self.store.read()
        with self.assertRaises(BankReviewError):
            self._native(statement_date="2026-03-31",
                                         beginning="-10.00", ending="-10.00", actor="synthetic-test")
        self.assertEqual(self.store.read().payload_hash, before.payload_hash)

    def test_unbalanced_statement_saves_nothing(self):
        self._post_line("nb-1", self.income.account_id)
        before = self.store.read()
        with self.assertRaises(BankReviewError) as ctx:
            self._native(statement_date="2026-03-31",
                                         beginning="0.00", ending="-9.00", actor="synthetic-test")
        self.assertIn("does not tie", str(ctx.exception).lower())
        self.assertEqual(self.store.read().payload_hash, before.payload_hash)
        self.assertEqual(self._bank_split_flag("nb-1"), "n")

    def test_a_later_statement_cannot_clear_the_same_line_twice(self):
        self._post_line("nb-1", self.income.account_id)
        self._native(statement_date="2026-03-31",
                                     beginning="0.00", ending="-10.00", actor="synthetic-test")
        with self.assertRaises(BankReviewError):
            self._native(statement_date="2026-03-31",
                                         beginning="-10.00", ending="15.00", actor="synthetic-test")
