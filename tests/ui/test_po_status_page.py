import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import purchases
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.purchases_page import PurchasesPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class PoStatusPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.vendor = services.save_party(self.win.workspace, {"kind": "vendor", "name": "Synthetic Supplies"})
        self.win.open_page("purchases")
        self.page = self.win.tabs.currentWidget()
        self.store = CompanyStore(self.win.workspace.path)

    def _create(self):
        return self.page.do_create_po({"vendor_id": self.vendor["id"], "date": "2026-03-01",
                                       "terms": "Net 30", "lines": [["Paper", "10.00"]]})

    def test_buttons_exist(self):
        self.assertIsInstance(self.page, PurchasesPage)
        self.assertIn("Close PO", self.page.buttons)
        self.assertIn("Reopen PO", self.page.buttons)

    def test_close_and_reopen_from_page(self):
        record = self._create()
        closed = self.page.do_close_po(record["po_id"])
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(self.page.po_table.item(0, 4).text(), "closed")
        self.assertIn("Closed purchase order PO-0001", self.page.notice.text())
        self.assertIsNone(self.page.do_close_po(record["po_id"]))
        self.assertIn("Not closed", self.page.notice.text())
        self.assertIn("already closed", self.page.notice.text())
        reopened = self.page.do_reopen_po(record["po_id"])
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(self.page.po_table.item(0, 4).text(), "open")
        self.assertIn("Reopened purchase order PO-0001", self.page.notice.text())
        self.assertIsNone(self.page.do_reopen_po(record["po_id"]))
        self.assertIn("Not reopened", self.page.notice.text())

    def test_closed_po_conversion_is_refused_until_reopened(self):
        record = self._create()
        self.page.do_close_po(record["po_id"])
        self.assertIsNone(self.page.do_convert_po(record["po_id"]))
        self.assertIn("Not converted", self.page.notice.text())
        self.assertIn("closed", self.page.notice.text())
        self.page.do_reopen_po(record["po_id"])
        self.assertEqual(self.page.do_convert_po(record["po_id"]), "BILL-0001")
        self.assertEqual(self.page.po_table.item(0, 4).text(), "converted")
        self.assertIsNone(self.page.do_close_po(record["po_id"]))
        self.assertIn("already converted", self.page.notice.text())

    def test_no_company_refusals(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        win = MainWindow(Path(other.name) / "config")
        self.addCleanup(win.close)
        page = PurchasesPage(win)
        self.assertIsNone(page.do_close_po("PO-0001"))
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_reopen_po("PO-0001"))
        self.assertIn("No company is open", page.notice.text())

    def test_pdf_still_works_for_closed_po(self):
        record = self._create()
        self.page.do_close_po(record["po_id"])
        data = self.page.do_pdf(record["po_id"])
        self.assertTrue(data.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
