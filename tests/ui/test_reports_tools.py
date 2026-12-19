import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtWidgets import QApplication

from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.reports_page import DrilldownDialog, ReportsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
FULL = ("2026-01-01", "2026-12-31")


def _row_index(page, text):
    for row in range(page.table.rowCount()):
        for column in range(page.table.columnCount()):
            item = page.table.item(row, column)
            if item is not None and item.text() == text:
                return row
    return None


class ReportsToolsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.win.open_page("reports")
        self.page = self.win.tabs.currentWidget()
        self.assertIsInstance(self.page, ReportsPage)

    def _set_kind(self, key):
        self.page.kind.setCurrentIndex(self.page.kind.findData(key))
        self.page.run()

    def _set_dates(self, start, end):
        from PySide6.QtCore import QDate
        self.page.start.setDate(QDate.fromString(start, "yyyy-MM-dd"))
        self.page.end.setDate(QDate.fromString(end, "yyyy-MM-dd"))
        self.page.run()

    def test_books_check_is_a_report_kind_with_passed_and_not_available_rows(self):
        self._set_kind("books_check")
        self.assertEqual(self.page._result.kind, "books_check")
        header = [self.page.table.horizontalHeaderItem(c).text() for c in range(3)]
        self.assertEqual(header, ["Check", "Result", "Detail"])
        rows = [[self.page.table.item(r, c).text() for c in range(3)]
                for r in range(self.page.table.rowCount())]
        by_name = {row[0]: row[1] for row in rows}
        self.assertEqual(by_name["Trial balance balanced"], "passed")
        self.assertEqual(by_name["Balance sheet balances"], "passed")
        self.assertEqual(by_name["Cash flow ties to cash accounts"], "passed")
        self.assertEqual(by_name["Unposted documents"], "not available")
        self.assertIn("Books Check", self.page.notice.text())
        self.assertTrue(self.page.exports["csv"].isEnabled())
        with mock.patch.object(DrilldownDialog, "exec") as shown:
            self.assertIsNone(self.page._on_double_click(0, 0))
        self.assertEqual(shown.call_count, 0)
        self.assertEqual(self.page.notice.text(), "No drill-down for this row.")

    def test_hide_zero_checkbox_refilters_profit_and_loss_rows(self):
        # A 2025 posting with four splits nets the one income account and the bank account to zero.
        path = self.win.workspace.path
        company_id = CompanyStore(path).read().metadata["company_id"]
        command = PostingCommand(str(uuid5(NAMESPACE_URL, "reports-tools-zero")), company_id, "2025-06-01",
                                 "USD", "Synthetic zero-net entry",
                                 (SplitInput(DemoEngine.BANK, "10.00"),
                                  SplitInput(DemoEngine.INCOME, "-10.00"),
                                  SplitInput(DemoEngine.INCOME, "10.00"),
                                  SplitInput(DemoEngine.BANK, "-10.00")))
        post_and_record(CompanyService(DemoEngine()), path, command, actor="reports-tools-test")
        self._set_kind("profit_and_loss")
        self._set_dates("2025-01-01", "2025-12-31")
        self.assertFalse(self.page.hide_zero.isChecked())
        self.assertIsNotNone(_row_index(self.page, "DEMO income (synthetic)"))
        self.page.hide_zero.setChecked(True)
        self.assertIsNone(_row_index(self.page, "DEMO income (synthetic)"))
        self.assertIsNotNone(_row_index(self.page, "Net income"))
        net_row = _row_index(self.page, "Net income")
        self.assertEqual(self.page.table.item(net_row, 2).text(), "0.00")

    def test_double_click_on_detail_row_shows_matching_transactions(self):
        self._set_kind("profit_and_loss")
        row = _row_index(self.page, "DEMO income (synthetic)")
        self.assertIsNotNone(row)
        with mock.patch.object(DrilldownDialog, "exec", return_value=0) as shown:
            rows = self.page._on_double_click(row, 1)
        self.assertEqual(shown.call_count, 1)
        self.assertEqual(len(rows), 2)
        self.assertEqual([r.amount for r in rows], [D("-125.25"), D("-40.00")])
        self.assertEqual(rows[0].other_accounts, ((DemoEngine.BANK, D("125.25")),))
        dialog = self.page.drilldown_dialog
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.table.item(0, 0).text(), "2026-03-01")
        self.assertEqual(dialog.table.item(0, 3).text(), "-125.25")
        self.assertIn("DEMO bank (synthetic) 125.25", dialog.table.item(0, 4).text())
        self.assertIn("Drill-down: 2 split(s)", self.page.notice.text())

    def test_double_click_on_total_row_says_no_drilldown(self):
        self._set_kind("profit_and_loss")
        net_row = _row_index(self.page, "Net income")
        with mock.patch.object(DrilldownDialog, "exec") as shown:
            self.assertIsNone(self.page._on_double_click(net_row, 0))
            self.assertIsNone(self.page._on_double_click(-1, 0))
            self.assertIsNone(self.page._on_double_click(99, 0))
        self.assertEqual(shown.call_count, 0)
        self.assertEqual(self.page.notice.text(), "No drill-down for this row.")

    def test_drill_account_refuses_missing_account_and_returns_empty_for_no_splits(self):
        self._set_kind("trial_balance")
        self.assertIsNone(self.page.drill_account(None))
        self.assertEqual(self.page.notice.text(), "No drill-down for this row.")
        self.assertEqual(self.page.drill_account("f" * 32), ())

    def test_drill_account_uses_whole_history_for_balance_sheet(self):
        self._set_kind("balance_sheet")
        rows = self.page.drill_account(DemoEngine.BANK)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].amount, D("125.25"))


if __name__ == "__main__":
    unittest.main()
