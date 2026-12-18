import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel, QTableWidget

from aera.company import CompanyService
from aera.company_records import update_group
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import PayRun
from aera.reconciliation import ReconciliationHistory
from aera.ar_ap import ReceivablesBook
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
TODAY = date.today().isoformat()


def _texts(page):
    return "\n".join(label.text() for label in page.findChildren(QLabel))


def _task_rows(page):
    table = page.tasks
    rows = []
    for row in range(table.rowCount()):
        rows.append([table.item(row, col).text() for col in range(3)])
    return rows


class DashboardCardTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _company(self, name="Synthetic Cards"):
        path = Path(self.folder.name) / f"{name}.aera"
        CompanyService(DemoEngine()).create(path, name=name)
        return path

    def _open(self, path):
        self.win._open(services.open_company(path, None))
        self.win.open_page("dashboard")
        return self.win.tabs.currentWidget()

    def test_no_company_shows_no_card_values(self):
        self.win.open_page("dashboard")
        page = self.win.tabs.currentWidget()
        self.assertEqual(_task_rows(page), [])
        self.assertIn("No company is open", _texts(page))

    def test_empty_company_has_zero_pay_runs_and_not_reconciled_yet(self):
        page = self._open(self._company())
        rows = _task_rows(page)
        self.assertEqual(rows[0][:2], ["Unapproved pay runs", "0"])
        self.assertEqual(rows[1][:2], ["Unmatched bank lines", "not available"])
        self.assertEqual(rows[2][:2], ["Receivables over 30 days old", "0"])
        self.assertIn("not reconciled yet", _texts(page))

    def test_only_draft_pay_runs_count_as_unapproved(self):
        path = self._company()
        store = CompanyStore(path)
        save_pay_run(store, PayRun("run-draft", date(2026, 3, 1), 2026, "Synthetic preparer", "draft", "", ()))
        save_pay_run(store, PayRun("run-ok", date(2026, 3, 2), 2026, "Synthetic preparer", "approved",
                                   "Synthetic approver", ()))
        page = self._open(path)
        self.assertEqual(_task_rows(page)[0][:2], ["Unapproved pay runs", "1"])

    def test_overdue_receivables_come_from_the_saved_aging(self):
        path = self._company()

        def add_invoice(book):
            book.create("AR", "INV-SYN-1", "Synthetic Customer", Decimal("250.00"), "2026-01-15")
            book.create("AR", "INV-SYN-2", "Synthetic Customer", Decimal("40.00"), TODAY)
            return book, None

        update_group(CompanyStore(path), "receivables", ReceivablesBook, add_invoice)
        page = self._open(path)
        self.assertEqual(_task_rows(page)[2][:2], ["Receivables over 30 days old", "250.00"])

    def test_latest_reconciliation_shows_date_and_difference(self):
        path = self._company()

        def record(history):
            history.record("acct-synthetic", "2026-02-28", "100.00", "0.00", ("split-1",))
            history.record("acct-synthetic", "2026-03-31", "150.00", "-2.50", ("split-2",))
            return history, None

        update_group(CompanyStore(path), "reconciliation", ReconciliationHistory, record)
        page = self._open(path)
        text = _texts(page)
        self.assertIn("statement 2026-03-31", text)
        self.assertIn("difference -2.50", text)

    def test_unavailable_value_is_not_shown_as_zero(self):
        page = self._open(self._company())
        self.assertEqual(_task_rows(page)[1][1], "not available")
        self.assertNotEqual(_task_rows(page)[1][1], "0")

    def test_demo_cards_are_read_from_the_demo_file(self):
        self.win.load_demo_company()
        self.win.open_page("dashboard")
        page = self.win.tabs.currentWidget()
        self.assertEqual(_task_rows(page)[0][:2], ["Unapproved pay runs", "0"])
        self.assertIn("DEMO", _texts(page))

    def test_reconciliation_text_for_unreadable_state(self):
        page = self._open(self._company())
        text = page._reconciliation_text({"status": "not available", "note": "bad record"})
        self.assertEqual(text, "Last reconciliation: not available (bad record).")


if __name__ == "__main__":
    unittest.main()
