import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.receivables_pages import DocumentsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}
TAX_ACCOUNT = DemoEngine.INCOME


class BillPurchaseTaxUiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.vendor_id = services.save_party(self.win.workspace, VENDOR)["id"]
        self.page = DocumentsPage(self.win)

    def _bill(self):
        self.page.doc_kind.setCurrentIndex(self.page.doc_kind.findData("AP"))
        self.page.doc_party.setCurrentIndex(self.page.doc_party.findData(self.vendor_id))
        self.page.doc_date.setText("2026-02-01")

    def test_bill_form_saves_purchase_tax_fields_and_total(self):
        self._bill()
        self.page.doc_amount.setText("200.00")
        self.page.doc_purchase_percent.setText("8.25")
        self.page.doc_purchase_account.setCurrentIndex(self.page.doc_purchase_account.findData(TAX_ACCOUNT))
        self.page.doc_purchase_source.setText("Synthetic vendor note")
        self.page.create_document()
        self.assertIn("Created BILL-0001", self.page.create_notice.text())
        row = services.list_documents(self.win.workspace, "AP")[0]
        self.assertEqual((row["total"], row["subtotal"], row["purchase_tax_amount"]),
                         ("216.50", "200.00", "16.50"))
        self.assertEqual(row["purchase_tax_percent"], "8.25")
        self.assertEqual(row["purchase_tax_account_id"], TAX_ACCOUNT)
        self.assertEqual(row["purchase_tax_source"], "Synthetic vendor note")
        self.assertEqual(self.page.doc_purchase_percent.text(), "")
        self.assertEqual(self.page.doc_purchase_source.text(), "")

    def test_bill_missing_source_is_refused_and_control_states_follow_kind(self):
        self._bill()
        self.assertFalse(self.page.doc_tax.isEnabled())
        self.assertTrue(self.page.doc_purchase_percent.isEnabled())
        self.assertIn("purchase tax", self.page.tax_hint.text().lower())
        self.page.doc_amount.setText("100.00")
        self.page.doc_purchase_percent.setText("5")
        self.page.doc_purchase_account.setCurrentIndex(self.page.doc_purchase_account.findData(TAX_ACCOUNT))
        self.page.create_document()
        self.assertIn("Not created: purchase tax needs a source", self.page.create_notice.text())
        self.assertEqual(services.list_documents(self.win.workspace, "AP"), [])
        self.page.doc_kind.setCurrentIndex(self.page.doc_kind.findData("AR"))
        self.assertTrue(self.page.doc_tax.isEnabled())
        self.assertFalse(self.page.doc_purchase_percent.isEnabled())
        self.assertFalse(self.page.doc_purchase_account.isEnabled())
        self.assertFalse(self.page.doc_purchase_source.isEnabled())


if __name__ == "__main__":
    unittest.main()
