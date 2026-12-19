import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.budgets_page import BudgetsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class BudgetToolsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page_with_budget(self):
        self.win.load_demo_company()
        services.save_budget_rows(self.win.workspace, "DEMO plan",
                                  [("Accounts", "2026-01", "100.00"), ("Rent", "2026-01", "40.00")])
        services.save_budget_rows(self.win.workspace, "DEMO plan",
                                  [("Accounts", "2026-01", "100.00"), ("Rent", "2026-01", "45.00")],
                                  reason="rent change")
        self.win.open_page("budgets")
        return self.win.tabs.currentWidget()

    def test_version_combos_populated_and_compare(self):
        page = self._page_with_budget()
        self.assertIsInstance(page, BudgetsPage)
        self.assertEqual(page.compare_a.count(), 2)
        self.assertEqual(page.compare_b.count(), 2)
        self.assertEqual(page.compare_a.currentData(), 1)
        self.assertEqual(page.compare_b.currentData(), 2)
        result = page.do_compare(1, 2)
        self.assertIsNotNone(result)
        self.assertEqual(page.comparison.rowCount(), 2)
        diffs = {page.comparison.item(r, 0).text(): page.comparison.item(r, 4).text()
                 for r in range(page.comparison.rowCount())}
        self.assertEqual(diffs, {"Accounts": "0.00", "Rent": "5.00"})
        self.assertIn("difference 5.00", page.compare_totals.text())
        self.assertIn("Compared version 1 with version 2", page.notice.text())

    def test_compare_refusal_is_shown(self):
        page = self._page_with_budget()
        self.assertIsNone(page.do_compare(1, 9))
        self.assertEqual(page.comparison.rowCount(), 0)
        self.assertIn("Not compared", page.notice.text())

    def test_export_writes_csv(self):
        page = self._page_with_budget()
        path = Path(self.folder.name) / "budget.csv"
        self.assertTrue(page.do_export(str(path)))
        text = path.read_text(encoding="utf-8")
        lines = text.split("\n")
        self.assertEqual(lines[0], "Account,Period,Amount")
        self.assertIn("Rent,2026-01,45.00", lines)
        self.assertIn("Exported DEMO plan", page.notice.text())

    def test_export_bad_folder_and_no_company(self):
        page = self._page_with_budget()
        self.assertFalse(page.do_export(str(Path(self.folder.name) / "missing" / "x.csv")))
        self.assertIn("Not exported", page.notice.text())
        self.win.close()
        self.win = MainWindow(Path(self.folder.name) / "config2")
        self.addCleanup(self.win.close)
        self.win.open_page("budgets")
        page = self.win.tabs.currentWidget()
        self.assertFalse(page.do_export(str(Path(self.folder.name) / "x.csv")))
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_compare(1, 2))
        self.assertIn("No company is open", page.notice.text())


if __name__ == "__main__":
    unittest.main()
