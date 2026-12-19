import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import party_book
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.inventory_page import InventoryPage, ReceiveBillDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def product_fields():
    return {"sku": "BL-1", "name": "Synthetic linked widget", "kind": "product",
            "sale_account_id": DemoEngine.INCOME, "purchase_account_id": DemoEngine.BANK,
            "track_stock": True, "reorder_point": "0"}


class InventoryBillLinkPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return InventoryPage(self.win)

    def _vendor(self):
        store = CompanyStore(self.win.workspace.path)
        return party_book.save_party(store, {"kind": "vendor", "name": "Synthetic Link Vendor",
                                             "default_terms": "", "address": "", "email": "", "phone": ""})

    def test_do_create_bill_and_refusals(self):
        page = self._page()
        vendor = self._vendor()
        item = page.do_create(product_fields())
        self.assertIsNotNone(item)
        self.assertIsNotNone(page.do_receive(item["item_id"], "4", "5.00", "2026-02-01"))
        bill_id = page.do_create_bill(item["item_id"], 0, vendor["id"])
        self.assertEqual(bill_id, "BILL-0001")
        self.assertIn("Bill BILL-0001 saved", page.notice.text())
        self.assertIn("Nothing was posted", page.notice.text())
        self.assertIsNone(page.do_create_bill(item["item_id"], 0, vendor["id"]))
        self.assertIn("Bill not created", page.notice.text())
        self.assertIsNone(page.do_create_bill(item["item_id"], 0, "missing-vendor"))
        self.assertIn("Bill not created", page.notice.text())
        self.assertIsNone(page.do_create_bill(item["item_id"], 7, vendor["id"]))
        self.assertIn("Bill not created", page.notice.text())

    def test_dialog_lists_movements_and_vendors(self):
        movements = [{"index": 0, "date": "2026-02-01", "quantity": "4", "unit_cost": "5.000000",
                      "value_change": "20.00", "reference": ""}]
        vendors = [{"id": "v1", "kind": "vendor", "name": "Synthetic Link Vendor"}]
        dialog = ReceiveBillDialog(movements, vendors)
        dialog.terms.setText("Net 30")
        values = dialog.values()
        self.assertEqual(values, {"movement_index": 0, "vendor_id": "v1", "terms": "Net 30"})

    def test_no_company_message(self):
        page = InventoryPage(self.win)
        self.assertIsNone(page.do_create_bill("x", 0, "y"))
        self.assertIn("No company is open", page.notice.text())


if __name__ == "__main__":
    unittest.main()
