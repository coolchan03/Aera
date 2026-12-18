import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel

from aera.budgets import BudgetError
from aera.ui import services
from aera.ui.budgets_page import NO_BUDGETS, BudgetsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def _texts(page):
    return "\n".join(label.text() for label in page.findChildren(QLabel))


class BudgetsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _open_demo(self):
        self.win.load_demo_company()
        self.win.open_page("budgets")
        return self.win.tabs.currentWidget()

    def test_page_opens_with_no_budgets_status_text(self):
        self.win.load_demo_company()
        self.win.open_page("budgets")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, BudgetsPage)
        self.assertIn(NO_BUDGETS, page.status.text())
        self.assertIn("[DEMO]", page.status.text())

    def test_saving_creates_version_one_and_variance_uses_saved_postings(self):
        page = self._open_demo()
        page.name_edit.setText("DEMO operating")
        page.lines.setRowCount(0)
        page._add_line_row("DEMO-INCOME", "2026-01", "100.00")
        page.save()
        self.assertIn("version 1", page.notice.text())
        self.assertEqual(page.budget_choice.currentText(), "DEMO operating")
        self.assertIn("version 1", page.status.text())
        self.assertGreaterEqual(page.variance.rowCount(), 1)

    def test_revision_without_reason_is_refused_and_nothing_is_saved(self):
        page = self._open_demo()
        page.name_edit.setText("B")
        page._add_line_row("A", "2026-01", "10")
        page.save()
        page.lines.item(0, 2).setText("20")
        page.reason_edit.setText("")
        page.save()
        self.assertIn("requires a reason", page.notice.text())
        book = services.budget_book(self.win.workspace)
        self.assertEqual(book.latest("B").lines[("A", "2026-01")], Decimal("10"))

    def test_revision_with_reason_creates_version_two_and_keeps_version_one(self):
        page = self._open_demo()
        page.name_edit.setText("B")
        page._add_line_row("A", "2026-01", "10")
        page.save()
        page.lines.item(0, 2).setText("20")
        page.reason_edit.setText("price change")
        page.save()
        book = services.budget_book(self.win.workspace)
        self.assertEqual(book.get("B", 1).lines[("A", "2026-01")], Decimal("10"))
        self.assertEqual(book.get("B", 2).lines[("A", "2026-01")], Decimal("20"))

    def test_bad_amount_is_refused_with_the_reason(self):
        page = self._open_demo()
        page.name_edit.setText("C")
        page._add_line_row("A", "2026-01", "ten")
        page.save()
        self.assertIn("not a number", page.notice.text())
        with self.assertRaises(BudgetError):
            services.save_budget_rows(self.win.workspace, "C", [("A", "2026-01", "ten")])

    def test_no_company_open_says_so_and_shows_no_figures(self):
        self.win.open_page("budgets")
        page = self.win.tabs.currentWidget()
        self.assertIn("No company is open", page.status.text())
        self.assertEqual(page.variance.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
