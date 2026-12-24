import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLabel, QTableWidget

from aera import bank_review
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.banking import BankingPage
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow
from tests.test_fresh_company_reconciliation import make_history_unverifiable

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = transactions

    def fetch(self, credential, since):
        return list(self.transactions)


def _texts(widget):
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def _task_values(page):
    table = page.tasks
    return {table.item(r, 0).text(): table.item(r, 1).text() for r in range(table.rowCount())}


class BankingPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _sync(self, workspace, transactions):
        return bank_review.sync_into_company(CompanyStore(workspace.path), adapter=FakeAdapter(transactions),
                                             credential=CRED, consent=CONSENT, since="2026-01-01",
                                             bank_account_id=BANK)

    def _demo_with_feed(self, transactions):
        self.win.load_demo_company()
        workspace = self.win.workspace
        self._sync(workspace, transactions)
        self.win.open_page("banking")
        return workspace, self.win.tabs.currentWidget()

    def test_card_is_not_available_until_a_feed_is_synced_then_counts_lines(self):
        self.win.load_demo_company()
        self.win.open_page("dashboard")
        dashboard = self.win.tabs.currentWidget()
        self.assertEqual(_task_values(dashboard)["Unmatched bank lines"], "not available")
        self._sync(self.win.workspace, [FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic")])
        self.win.pages["dashboard"].refresh()
        self.assertEqual(_task_values(dashboard)["Unmatched bank lines"], "1")

    def test_synced_zero_lines_show_zero_not_not_available(self):
        self.win.load_demo_company()
        self._sync(self.win.workspace, [])
        self.win.open_page("dashboard")
        self.assertEqual(_task_values(self.win.tabs.currentWidget())["Unmatched bank lines"], "0")

    def test_page_lists_lines_with_status(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a"),
                                                FeedTransaction("p2", "2026-03-03", D("9.00"), "Synthetic b")])
        table = page.findChildren(QTableWidget)[0]
        self.assertEqual(table.rowCount(), 2)
        self.assertEqual(table.item(0, 3).text(), "unmatched")
        self.assertIn("Unmatched: 2", _texts(page))

    def test_post_without_category_is_refused_with_visible_message(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        page.table.selectRow(0)
        page._on_post()
        self.assertIn("Nothing was posted", page.notice.text())
        self.assertIn("choose an offset account", page.notice.text())

    def test_categorise_then_post_updates_status_and_ledger(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        page.do_categorise("p1", INCOME)
        self.assertEqual(page.table.item(0, 3).text(), "categorised")
        page.do_post("p1")
        self.assertEqual(page.table.rowCount(), 0)  # nothing left to review
        page.show_lines.setCurrentIndex(1)
        self.assertEqual(page.table.item(0, 3).text(), "posted")
        self.assertIn("Posted", page.notice.text())

    def test_categorise_unknown_account_is_refused(self):
        workspace, page = self._demo_with_feed([FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        page.do_categorise("p1", "f" * 32)
        self.assertEqual(page.table.item(0, 3).text(), "unmatched")

    def test_post_without_engine_is_refused(self):
        path = Path(self.folder.name) / "real.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic Real")
        self.win._open(services.open_company(path, None))
        self._sync(self.win.workspace, [FeedTransaction("p1", "2026-03-02", D("-4.00"), "Synthetic a")])
        bank_review.categorise(CompanyStore(path), "p1", INCOME, {INCOME})
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BankingPage)
        page.table.selectRow(0)
        page._on_post()
        self.assertIn("native GnuCash engine", page.notice.text())

    def test_warning_is_visible_at_the_top_when_a_reconciled_transaction_changed(self):
        workspace, page = self._demo_with_feed([])
        from aera.audit_log import _hash_of
        entry = {"sequence": 1, "timestamp": "2026-04-02T12:00:00+00:00", "actor": "synthetic-user",
                 "command_id": "cmd-1", "action": "delete", "transaction_id": "txn-1",
                 "before": {"posted_on": "2026-04-02", "description": "Synthetic",
                            "splits": [{"account_id": BANK, "value": "5.00", "memo": ""}]},
                 "after": {}, "reason": "Synthetic removal", "reconciled_touched": True,
                 "previous_hash": "0" * 64}
        entry["entry_hash"] = _hash_of(entry)
        entries = [entry]
        with patch.object(bank_review, "saved_audit_entries", return_value=entries):
            page.refresh()
        self.assertFalse(page.warning.isHidden())
        self.assertIn("Warning: 1 change(s) to reconciled transactions", page.warning.text())
        self.assertIs(page.layout().itemAt(0).widget(), page.warning)

    def test_no_warning_when_no_reconciled_transaction_changed(self):
        workspace, page = self._demo_with_feed([])
        with patch.object(bank_review, "saved_audit_entries", return_value=[]):
            page.refresh()
        self.assertTrue(page.warning.isHidden())

    def test_reconcile_without_change_history_is_refused_and_nothing_is_saved(self):
        workspace, page = self._demo_with_feed([])
        make_history_unverifiable(CompanyStore(workspace.path), workspace.path)
        page.do_reconcile("2026-03-31", "0.00", "0.00")
        self.assertIn("Change history is not available", page.notice.text())
        self.assertNotIn("reconciliation", load_state(CompanyStore(workspace.path)))

    def test_reconcile_notice_says_controlled_engine(self):
        workspace, page = self._demo_with_feed([])
        with patch.object(bank_review, "saved_audit_entries", return_value=[]):
            page.do_reconcile("2026-03-31", "0.00", "0.00",
                              confirmed=bank_review.reconciliation_preview(
                                  CompanyStore(workspace.path), statement_date="2026-03-31", beginning="0.00",
                                  ending="0.00", audit_entries=[]))
        self.assertIn("[DEMO]", page.notice.text())
        self.assertIn("controlled engine", page.notice.text())
        self.assertIn("No GnuCash flags were written", page.notice.text())


if __name__ == "__main__":
    unittest.main()
