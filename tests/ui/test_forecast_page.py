import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import party_book
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.forecast_page import ForecastPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class ForecastPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        page = ForecastPage(self.win)
        store = CompanyStore(self.win.workspace.path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic customer"})
        party_book.create_document(store, "AR", customer["id"], "100.00", "2026-01-10")
        party_book.create_document(store, "AR", customer["id"], "200.00", "2026-02-10")
        return page

    def test_no_company_message(self):
        page = ForecastPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_run("AR", "6", "3"))

    def test_run_shows_history_and_forecast_rows(self):
        page = self._page()
        result = page.do_run("AR", "3", "2", "2026-03-31")
        self.assertIsNotNone(result)
        self.assertEqual(str(result["monthly_forecast"]), "100.00")
        self.assertEqual(page.table.rowCount(), 5)
        rows = [(page.table.item(r, 0).text(), page.table.item(r, 1).text(),
                 page.table.item(r, 2).text()) for r in range(page.table.rowCount())]
        self.assertEqual(rows[0], ("History", "2026-01", "100.00"))
        self.assertEqual(rows[1], ("History", "2026-02", "200.00"))
        self.assertEqual(rows[2], ("History", "2026-03", "0.00"))
        self.assertEqual(rows[3], ("Forecast", "2026-04", "100.00"))
        self.assertEqual(rows[4], ("Forecast", "2026-05", "100.00"))
        self.assertIn("100.00", page.summary.text())
        self.assertIn("200.00", page.summary.text())
        self.assertIn("mean of past months", page.notice.text())

    def test_export_and_refusals(self):
        page = self._page()
        page.refresh()
        self.assertFalse(page.do_export(str(Path(self.folder.name) / "empty.csv")))
        self.assertIn("Run the forecast first", page.notice.text())
        self.assertIsNone(page.do_run("XX", "3", "2", "2026-03-31"))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Kind", page.notice.text())
        self.assertIsNone(page.do_run("AR", "0", "2", "2026-03-31"))
        self.assertIsNone(page.do_run("AR", "3", "2", "bad-date"))
        self.assertEqual(page.table.rowCount(), 0)
        page.do_run("AR", "3", "2", "2026-03-31")
        target = Path(self.folder.name) / "forecast.csv"
        self.assertTrue(page.do_export(str(target)))
        text = target.read_text(encoding="utf-8")
        self.assertIn("Forecast,2026-04,100.00", text)
        self.assertIn("exported to", page.notice.text())

    def test_bills_kind_uses_bills(self):
        page = self._page()
        store = CompanyStore(self.win.workspace.path)
        vendor = party_book.save_party(store, {"kind": "vendor", "name": "Synthetic vendor"})
        party_book.create_document(store, "AP", vendor["id"], "75.00", "2026-02-01")
        result = page.do_run("AP", "1", "1", "2026-02-28")
        self.assertEqual(str(result["monthly_forecast"]), "75.00")
        self.assertEqual(page.table.item(0, 2).text(), "75.00")


    def test_saved_versions_save_show_export_and_refuse_bad_input(self):
        page = self._page()
        self.assertIsNone(page.do_save_version("Plan", "Preparer", ""))
        self.assertIn("Run the forecast first", page.notice.text())
        page.do_run("AR", "3", "2", "2026-03-31")
        self.assertIsNone(page.do_save_version("", "Preparer", ""))
        self.assertIn("not saved", page.notice.text())
        saved = page.do_save_version("Plan", "Preparer", "")
        self.assertIsNotNone(saved)
        self.assertEqual(saved.version, 1)
        self.assertEqual(page.versions_table.rowCount(), 1)
        self.assertEqual(page.versions_table.item(0, 0).text(), "Plan")
        duplicate = page.do_save_version("Plan", "Preparer", "")
        self.assertIsNotNone(duplicate)
        self.assertEqual(page.versions_table.rowCount(), 1)
        store = CompanyStore(self.win.workspace.path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic customer 2"})
        party_book.create_document(store, "AR", customer["id"], "300.00", "2026-03-10")
        page.do_run("AR", "3", "2", "2026-03-31")
        self.assertIsNone(page.do_save_version("Plan", "Preparer", ""))
        self.assertIn("reason", page.notice.text())
        revised = page.do_save_version("Plan", "Preparer", "New March invoice")
        self.assertEqual(revised.version, 2)
        self.assertEqual(page.versions_table.rowCount(), 2)
        page.versions_table.selectRow(0)
        shown = page.do_show_version()
        self.assertIsNotNone(shown)
        self.assertEqual(page.table.rowCount(), 3)
        self.assertIn("Saved v1", page.table.item(0, 0).text())
        target = Path(self.folder.name) / "plan.csv"
        self.assertTrue(page.do_export_version(target))
        self.assertIn("Forecast,Version,Party,Period,Amount", target.read_text(encoding="utf-8"))
        page.refresh()
        self.assertEqual(page.versions_table.rowCount(), 2)
        self.assertIsNone(page.do_show_version())


if __name__ == "__main__":
    unittest.main()
