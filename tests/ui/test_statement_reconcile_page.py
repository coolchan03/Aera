import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from tests import test_statement_reconcile as base
from aera.ui.worksheets import StatementReconcilePage


class Window:
    def __init__(self, workspace):
        self.workspace = workspace

    def refresh_receivables(self):
        pass


class Tests(unittest.TestCase):
    setUp, post = base.Tests.setUp, base.Tests.post

    def results(self, page):
        return {page.results.item(r, 0).text(): page.results.item(r, 2).text() for r in range(page.results.rowCount())}

    def test_ticking_updates_the_difference_at_once(self):
        QApplication.instance() or QApplication([])
        self.post("2026-01-02", "Opening", "1000.00")
        self.post("2026-01-10", "Rent", "-400.00")
        page = StatementReconcilePage(Window(self.ws))
        page.add("statement", [self.bank, "2026-01-31", "1000.00"])
        page.load_from_books()
        grid = page.grids["items"]
        self.assertEqual((grid.rowCount(), self.results(page)["Difference"]), (2, "1000.00"))
        grid.selectRow(0)
        page.tick_selected()
        self.assertEqual((grid.item(0, 4).text(), self.results(page)["Difference"]), ("yes", "0.00"))
        page.tick_all()
        self.assertEqual(self.results(page)["Difference"], "400.00")
        grid.item(1, 4).setText("")  # typed or picked in the cell
        self.assertEqual(self.results(page)["Difference"], "0.00")
        page.act("finish")
        self.assertIn("1 entry", page.notice.text())


if __name__ == "__main__":
    unittest.main()
