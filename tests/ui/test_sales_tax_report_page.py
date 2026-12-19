import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera import party_book, sales_tax_store
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.sales_tax_report_page import SalesTaxReportPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
PAYABLE = "c" * 32
RATE = {"name": "Synthetic City", "rate_percent": "8.25", "payable_account_id": PAYABLE,
        "source_note": "Synthetic test rate, not a real jurisdiction"}


class SalesTaxReportPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _synthetic(self):
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
        self.win.workspace = services.open_company(path)
        store = CompanyStore(path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic Customer"})["id"]
        return store, customer

    def test_no_company_message_and_demo_status(self):
        page = SalesTaxReportPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIn("No tax return", page.status.text())
        self.win.load_demo_company()
        page.refresh()
        self.assertTrue(page.status.text().startswith("[DEMO]"))
        summary = page.do_run("2026-01-01", "2026-12-31")
        self.assertEqual(summary["rows"], [])
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("No taxed invoices", page.notice.text())
        self.assertIn("Nothing was filed", page.notice.text())

    def test_run_fills_table_totals_and_export_writes_csv(self):
        store, customer = self._synthetic()
        rate = sales_tax_store.save_rate(store, RATE)
        party_book.create_document(store, "AR", customer, "100.00", "2026-02-01", tax_rate_id=rate["rate_id"])
        party_book.create_document(store, "AR", customer, "40.00", "2026-02-03")
        page = SalesTaxReportPage(self.win)
        self.assertFalse(page.do_export(Path(self.folder.name) / "before.csv"))
        self.assertIn("Run the report first", page.notice.text())
        summary = page.do_run("2026-02-01", "2026-02-28")
        self.assertIsNotNone(summary)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual([page.table.item(0, c).text() for c in range(7)],
                         ["Synthetic City", "8.25", "1", "100.00", "8.25", "0.00", "8.25"])
        self.assertIn("tax collected 8.25", page.totals.text())
        self.assertIn("Untaxed invoices in period: 1", page.totals.text())
        self.assertIn("Nothing was filed", page.notice.text())
        out = Path(self.folder.name) / "report.csv"
        self.assertEqual(page.do_export(out), out)
        text = out.read_text(encoding="utf-8")
        self.assertIn("Rate,Percent,Invoice count,Taxable sales,Tax collected,Posted to account,Difference", text)
        self.assertIn("Synthetic City,8.25,1,100.00,8.25,0.00,8.25", text)
        self.assertIn("CSV exported", page.notice.text())

    def test_bad_period_and_bad_export_path_show_messages(self):
        self._synthetic()
        page = SalesTaxReportPage(self.win)
        self.assertIsNone(page.do_run("2026-02-28", "2026-02-01"))
        self.assertIn("Start date must be on or before", page.notice.text())
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIsNone(page.do_run("bad", "2026-02-01"))
        self.assertIn("Report not available", page.notice.text())
        page.do_run("2026-02-01", "2026-02-28")
        missing_dir = Path(self.folder.name) / "no-such-folder" / "out.csv"
        self.assertFalse(page.do_export(missing_dir))
        self.assertIn("CSV not exported", page.notice.text())

    def test_refresh_clears_report(self):
        store, customer = self._synthetic()
        rate = sales_tax_store.save_rate(store, RATE)
        party_book.create_document(store, "AR", customer, "100.00", "2026-02-01", tax_rate_id=rate["rate_id"])
        page = SalesTaxReportPage(self.win)
        page.do_run("2026-02-01", "2026-02-28")
        self.assertEqual(page.table.rowCount(), 1)
        page.refresh()
        self.assertEqual(page.table.rowCount(), 0)
        self.assertEqual(page.totals.text(), "")
        self.assertIsNone(page._summary)
        self.assertIn("run the report", page.notice.text())


if __name__ == "__main__":
    unittest.main()
