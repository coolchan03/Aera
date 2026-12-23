import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import sample_company, services, worksheets
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class WorksheetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = MainWindow(Path(folder.name) / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.window.workspace = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())

    def results(self, key):
        page = worksheets.PAGES[key](self.window)
        page.calculate()
        table = page.results
        return page, [[table.item(r, c).text() for c in range(table.columnCount())]
                      for r in range(table.rowCount())]

    def test_every_screen_works_out_the_test_company_data_and_saves_it(self):
        expected = {"orders": ["estimate", "1", "750.00"], "mileage": ["VAN", "2026", "40", "80.00", "20.00"],
                    "funds": ["Reserve", "12000.00", "8000.00", "4000.00"], "jobs": ["Job A", "All", "650.00"],
                    "group": ["Consolidated", "Cash", "500.00"], "close": ["2026-11", "Review open bills", "no"]}
        for key, row in expected.items():
            page, rows = self.results(key)
            self.assertIn(row, rows, f"{key}: {page.notice.text()} {rows}")
            self.assertTrue(page.save(), f"{key}: {page.notice.text()}")
            self.window.open_page(key)
            self.assertIn(key, self.window.pages)

    def test_a_bad_row_is_named_and_not_saved(self):
        page = worksheets.JobCostsPage(self.window)
        page.add("costs", ["Job B", "labor", "lots"])
        self.assertFalse(page.save())
        self.assertIn("lots", page.notice.text())
        self.assertEqual(worksheets.JobCostsPage(self.window).grids["costs"].rowCount(), 2)

    def test_converting_an_estimate_makes_one_invoice(self):
        page = worksheets.OrdersPage(self.window)
        before = len(services.list_documents(self.window.workspace, "AR"))
        page.grids["orders"].selectRow(0)
        page.convert_selected()
        self.assertEqual(len(services.list_documents(self.window.workspace, "AR")), before + 1, page.notice.text())
        page.grids["orders"].selectRow(0)
        page.convert_selected()
        self.assertIn("already converted", page.notice.text())
        self.assertEqual(len(services.list_documents(self.window.workspace, "AR")), before + 1)
