"""Second click on the same reconciliation in the banking screen returns the saved result (controlled engine,
demo company). Synthetic data only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QInputDialog

from aera import bank_review
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.storage import CompanyStore
from aera.ui.banking import BankingPage
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
CONSENT = Consent(provider="synthetic-provider", granted_by="owner", scope="read-transactions")
CRED = Credential("synthetic-provider", "SYNTHETIC-SECRET")


class FakeAdapter:
    def __init__(self, transactions):
        self.transactions = list(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


class BankingRetryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_second_click_on_the_same_statement_reports_the_saved_result(self):
        self.win.load_demo_company()
        workspace = self.win.workspace
        bank_review.sync_into_company(CompanyStore(workspace.path),
                                      adapter=FakeAdapter([FeedTransaction("p1", "2026-03-02", D("-10.00"),
                                                                           "Synthetic")]),
                                      credential=CRED, consent=CONSENT, since="2026-01-01", bank_account_id=BANK)
        self.win.open_page("banking")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BankingPage)
        page.do_categorise("p1", INCOME)
        page.do_post("p1")
        answers = [("100.00", True), ("90.00", True), ("2026-03-31", True)] * 2
        # The demo file has no audit group; an empty history is stated explicitly, as the existing banking tests do.
        with patch.object(QInputDialog, "getText", side_effect=answers), \
                patch.object(bank_review, "saved_audit_entries", return_value=[]), \
                patch.object(BankingPage, "confirm_reconciliation", return_value=True):
            page._on_reconcile()
            self.assertIn("[DEMO] Reconciliation recorded", page.notice.text())
            page._on_reconcile()
        self.assertIn("[DEMO] Reconciliation recorded", page.notice.text())
        self.assertNotIn("No cleared lines", page.notice.text())
        records = load_state(CompanyStore(workspace.path))["reconciliation"].records(BANK)
        self.assertEqual(len(records), 1)


if __name__ == "__main__":
    unittest.main()
