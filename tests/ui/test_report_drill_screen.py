"""Double-clicking a name in Purchases by Vendor shows that vendor's bills (M10). Offscreen Qt, synthetic data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QMessageBox

from aera.ui import services
from aera.ui.reports_page import ReportsPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class ReportDrillScreenTests(unittest.TestCase):
    def test_a_vendor_row_opens_its_bills(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        window = MainWindow(Path(folder.name) / "config")
        self.addCleanup(window.deleteLater)
        window.workspace = services.create_company(Path(folder.name) / "D.aera", "D", ControlledLedgerEngine())
        vend = services.save_party(window.workspace, {"kind": "vendor", "name": "Vend Synthetic"})["id"]
        bill = services.create_document(window.workspace, "AP", vend, "80.00", "2026-03-10")
        bill_id = bill["id"] if isinstance(bill, dict) else bill
        services.post_document(window.workspace, bill_id)
        page = ReportsPage(window)
        page.start.setDate(page.start.date().fromString("2026-01-01", "yyyy-MM-dd"))
        page.end.setDate(page.end.date().fromString("2026-12-31", "yyyy-MM-dd"))
        page.kind.setCurrentIndex(page.kind.findData("by_vendor"))
        page.run()
        row = next(r for r in range(page.table.rowCount())
                   if page.table.item(r, 0) and page.table.item(r, 0).text() == "Vend Synthetic")
        with mock.patch.object(QMessageBox, "information") as shown:
            page.table.cellDoubleClicked.emit(row, 1)
        shown.assert_called_once()
        self.assertEqual(shown.call_args.args[1:], ("Vend Synthetic",
                                                    f"2026-03-10  {bill_id}: total 80.00, credits 0.00, "
                                                    "paid 0.00, open 80.00"))

    def test_a_job_amount_opens_its_entries(self):
        from decimal import Decimal as D
        from aera.ui import entry_service
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        window = MainWindow(Path(folder.name) / "config")
        self.addCleanup(window.deleteLater)
        ws = window.workspace = services.create_company(Path(folder.name) / "J.aera", "J", ControlledLedgerEngine())
        rows = entry_service.accounts(ws)
        bank = next(i for i, n, k in rows if k == "BANK")
        expense = next(i for i, _n, k in rows if k == "EXPENSE")
        entry_service.post_command(ws, entry_service.new_register_command(ws, bank, expense, "2026-05-01",
                                                                          "Lumber [Job: Kitchen]", D("-300.00"), None))
        saved = entry_service.saved_postings(ws)[-1]
        split_id = next(f"{saved['command_id']}:{i}" for i, (account, _value) in enumerate(saved["splits"])
                        if account == expense)
        page = ReportsPage(window)
        page.start.setDate(page.start.date().fromString("2026-01-01", "yyyy-MM-dd"))
        page.end.setDate(page.end.date().fromString("2026-12-31", "yyyy-MM-dd"))
        page.kind.setCurrentIndex(page.kind.findData("by_job"))
        page.run()
        column = next(c for c in range(page.table.columnCount()) if page.table.horizontalHeaderItem(c).text() == "Kitchen")
        row = next(r for r in range(page.table.rowCount()) if page.table.item(r, 0).text() == "Expense")
        with mock.patch.object(QMessageBox, "information") as shown:
            page.table.cellDoubleClicked.emit(row, column)
        self.assertEqual(shown.call_args.args[2],
                         f"2026-05-01  Lumber [Job: Kitchen]: 300.00  [{split_id}]")


if __name__ == "__main__":
    unittest.main()
