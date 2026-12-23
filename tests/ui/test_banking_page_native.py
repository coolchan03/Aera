"""Banking review screen on a real GnuCash book: categorise, match, post and reconcile through the
BankingPage widgets with the native GnuCash engine. Synthetic data only; gated like the other native tests."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from PySide6.QtWidgets import QApplication

from aera import bank_review
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import GnuCashEngine
from aera.feeds import Consent, Credential, FeedTransaction
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.banking import BankingPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class _Adapter:
    def __init__(self, transactions):
        self.transactions = list(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
                     "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class BankingPageNativeTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[2] / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="native-banking-ui-", dir=runtime)
        self.addCleanup(self.folder.cleanup)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), Path(self.folder.name) / "stage")
        service = CompanyService(self.engine)
        self.path = Path(self.folder.name) / "Native banking review.aera"
        service.create(self.path, name="Native banking review synthetic")
        self.store = CompanyStore(self.path)
        snapshot = self.store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        self.bank = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        self.income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win._open(services.open_company(self.path, self.engine))

    def _sync(self, transactions):
        bank_review.sync_into_company(self.store, adapter=_Adapter(transactions), credential=CRED,
                                      consent=CONSENT, since="2026-01-01", bank_account_id=self.bank.account_id)

    def _page(self):
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BankingPage)
        page.show_lines.setCurrentIndex(page.show_lines.count() - 1)  # "All lines": posted and matched leave "To review"
        return page

    def _native_transactions(self):
        snapshot = self.store.read()
        native = self.engine.inspect(snapshot.native_payload, snapshot.metadata)
        return native.details["transactions"]

    def _bank_split_flag(self, provider_id):
        line = bank_review.read_book(self.store).line(provider_id)
        entry = next(p for p in read_postings(self.store) if p["command_id"] == line.command_id)
        transaction = next(t for t in self._native_transactions() if t["id"] == entry["native_transaction_id"])
        return next(s["reconcile"] for s in transaction["splits"] if s["account_id"] == self.bank.account_id)

    def test_screen_categorise_post_and_reconcile_write_native_book(self):
        self._sync([FeedTransaction("nb-1", "2026-03-02", D("-10.00"), "Synthetic payee")])
        page = self._page()
        self.assertEqual(page.table.item(0, 3).text(), "unmatched")

        page.do_categorise("nb-1", self.income.account_id)
        self.assertEqual(page.table.item(0, 3).text(), "categorised")
        self.assertIn("Nothing has been posted yet", page.notice.text())
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self.store.read().generation, 0)

        page.do_post("nb-1")
        self.assertEqual(page.table.item(0, 3).text(), "posted")
        self.assertIn("Posted. Receipt generation 1.", page.notice.text())
        self.assertEqual(self.store.read().generation, 1)
        descriptions = [t["description"] for t in self._native_transactions()]
        self.assertEqual(len(descriptions), 1)
        self.assertTrue(descriptions[0].startswith("Synthetic payee"), descriptions[0])
        self.assertEqual(len(read_postings(self.store)), 1)
        self.assertEqual(self._bank_split_flag("nb-1"), "n")

        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-03-31",
                                                     beginning="0.00", ending="-10.00")
        self.assertTrue(preview.balanced)
        page.do_reconcile("2026-03-31", "0.00", "-10.00", confirmed=preview)
        self.assertIn("Reconciled natively in GnuCash: 1 cleared line(s)", page.notice.text())
        self.assertIn("difference 0.", page.notice.text())
        self.assertEqual(self._bank_split_flag("nb-1"), "y")
        self.assertEqual(len(read_postings(self.store)), 1)
        records = load_state(self.store)["reconciliation"].records(self.bank.account_id)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].cleared_ids, ("nb-1",))

    def test_screen_match_links_a_feed_line_to_a_native_posting_without_a_new_posting(self):
        workspace = self.win.workspace
        command = entry_service.new_register_command(workspace, self.bank.account_id, self.income.account_id,
                                                     "2026-03-05", "Synthetic receipt", D("25.00"), None)
        entry_service.post_command(workspace, command)
        self._sync([FeedTransaction("nb-m", "2026-03-05", D("25.00"), "Synthetic receipt")])
        page = self._page()
        self.assertEqual(page.table.item(0, 3).text(), "unmatched")

        page.table.selectRow(0)
        candidates = page.match_candidates()
        self.assertIn(command.command_id, [p["command_id"] for p, _value in candidates])
        transactions_before = len(self._native_transactions())
        postings_before = len(read_postings(self.store))
        generation_before = self.store.read().generation

        page.do_match("nb-m", command.command_id)
        self.assertEqual(page.table.item(0, 3).text(), "matched")
        self.assertIn("Line matched to the existing entry. No new posting was made.", page.notice.text())
        self.assertEqual(self.store.read().generation, generation_before)
        self.assertEqual(len(self._native_transactions()), transactions_before)
        self.assertEqual(len(read_postings(self.store)), postings_before)

    def test_screen_refuses_unbalanced_statement_and_writes_no_native_flag(self):
        self._sync([FeedTransaction("nb-1", "2026-03-02", D("-10.00"), "Synthetic payee")])
        page = self._page()
        page.do_categorise("nb-1", self.income.account_id)
        page.do_post("nb-1")
        preview = bank_review.reconciliation_preview(self.store, statement_date="2026-03-31",
                                                     beginning="0.00", ending="-9.00")
        self.assertFalse(preview.balanced)
        page.do_reconcile("2026-03-31", "0.00", "-9.00", confirmed=preview)
        self.assertIn("does not tie", page.notice.text())
        self.assertIn("Nothing was saved", page.notice.text())
        self.assertEqual(self._bank_split_flag("nb-1"), "n")
        self.assertIsNone(load_state(self.store).get("reconciliation"))


if __name__ == "__main__":
    unittest.main()
