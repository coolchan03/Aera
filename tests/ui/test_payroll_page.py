import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel

from aera.company import CompanyService
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_v1 import approve_run, run_payroll
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.shell import MainWindow
from test_payroll_posting import account_ids
from test_payroll_posting_service import META, ControlledEngine
from test_payroll_v1 import emp, no_tax_confirmed

APP = QApplication.instance() or QApplication([])
DIALOG = "aera.ui.payroll_page.QInputDialog.getText"


def _cells(page):
    table = page.table
    return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]


class PayrollPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.path = Path(self.folder.name) / "payroll-ui.aera"
        CompanyStore.create(self.path, META, b"controlled fixture")
        save_pay_run(CompanyStore(self.path), run_payroll("RUN-U1", date(2026, 6, 15), [emp()], "Preparer A",
                                                          2026, no_tax_confirmed()))
        self.accounts = account_ids()

    def _open(self, service=None):
        workspace = services.open_company(self.path, None)
        if service is not None:
            workspace = services.Workspace(workspace.path, workspace.name, False, service)
        self.win._open(workspace)
        self.win.open_page("payroll")
        return self.win.tabs.currentWidget()

    def _select_first(self, page):
        page.table.selectRow(0)

    def test_draft_run_shows_pending_native_and_only_approve_is_enabled(self):
        page = self._open()
        self._select_first(page)
        self.assertEqual(_cells(page)[0][:4], ["RUN-U1", "2026-06-15", "draft", "pending native"])
        self.assertTrue(page.approve_button.isEnabled())
        self.assertFalse(page.post_button.isEnabled())

    def test_no_payroll_accounts_says_posting_is_refused(self):
        page = self._open()
        self.assertIn("no payroll journal accounts", "\n".join(l.text() for l in page.findChildren(QLabel)))

    def test_approve_then_post_without_accounts_stays_pending_with_the_reason(self):
        page = self._open()
        self._select_first(page)
        with mock.patch(DIALOG, return_value=("Approver B", True)):
            page.approve_button.click()
        self._select_first(page)
        self.assertEqual(_cells(page)[0][2], "approved")
        with mock.patch(DIALOG, return_value=("Preparer C", True)):
            page.post_button.click()
        self.assertIn("missing journal accounts", page.notice.text())
        self.assertEqual(_cells(page)[0][3], "pending native")
        self.assertEqual(load_pay_runs(CompanyStore(self.path))[0].journal_status, "pending native")

    def test_no_native_engine_says_pending_native_and_posts_nothing(self):
        page = self._open()
        self._select_first(page)
        with mock.patch(DIALOG, return_value=("Approver B", True)):
            page.approve_button.click()
        self._select_first(page)
        with mock.patch("aera.ui.services.payroll_accounts", return_value=self.accounts), \
                mock.patch(DIALOG, return_value=("Preparer C", True)):
            page.post_button.click()
        self.assertIn("pending native", page.notice.text())
        self.assertIn("AERA_GNUCASH_PYTHON", page.notice.text())
        self.assertNotIn("posted", _cells(page)[0][3])

    def test_post_with_a_native_engine_shows_the_transaction_and_retry_does_not_repost(self):
        engine = ControlledEngine(self.accounts)
        page = self._open(service=CompanyService(engine))
        self._select_first(page)
        with mock.patch(DIALOG, return_value=("Approver B", True)):
            page.approve_button.click()
        self._select_first(page)
        with mock.patch("aera.ui.services.payroll_accounts", return_value=self.accounts), \
                mock.patch(DIALOG, return_value=("Preparer C", True)):
            page.post_button.click()
            row = _cells(page)[0]
            self.assertEqual(row[3], "posted native (" + row[4] + ")")
            self.assertEqual(len(row[4]), 32)
            self.assertIn(row[4], page.notice.text())
            self.assertFalse(page.post_button.isEnabled())
            # A second post from a stale selection goes through the service and returns the same receipt.
            saved = services.post_pay_run_to_ledger(services.Workspace(self.path, "x", False, CompanyService(engine)),
                                                    "RUN-U1", "Preparer C", accounts=self.accounts)
        self.assertEqual(saved.native_transaction_id, row[4])
        self.assertEqual(len(engine.posts), 1)


if __name__ == "__main__":
    unittest.main()
