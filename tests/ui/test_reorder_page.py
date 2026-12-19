import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import inventory, party_book, purchases
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.reorder_page import ReorderDialog, ReorderPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
SALE = DemoEngine.INCOME
PURCHASE = DemoEngine.BANK


def item_fields(**overrides):
    fields = {"sku": "R-1", "name": "Synthetic widget", "kind": "product",
              "sale_account_id": SALE, "purchase_account_id": PURCHASE,
              "track_stock": True, "reorder_point": "5"}
    fields.update(overrides)
    return fields


class ReorderPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return ReorderPage(self.win)

    def _store(self):
        return CompanyStore(self.win.workspace.path)

    def test_no_company_message(self):
        page = ReorderPage(self.win)
        self.assertIn("No company is open", page.notice.text())

    def test_empty_state_and_table(self):
        page = self._page()
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("No items are below their reorder point", page.notice.text())
        store = self._store()
        low = inventory.create_item(store, item_fields(sku="LOW-1", name="Low widget", reorder_point="5"))
        inventory.receive_stock(store, low["item_id"], "2", "3.00", "2026-02-01")
        ok = inventory.create_item(store, item_fields(sku="OK-1", name="Stocked widget", reorder_point="1"))
        inventory.receive_stock(store, ok["item_id"], "4", "1.00", "2026-02-01")
        page.refresh()
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "LOW-1")
        self.assertEqual(page.table.item(0, 1).text(), "Low widget")
        self.assertEqual(page.table.item(0, 2).text(), "2")
        self.assertEqual(page.table.item(0, 3).text(), "5")
        self.assertEqual(page.table.item(0, 4).text(), "3")
        self.assertEqual(page.table.item(0, 6).text(), "6.00")

    def test_create_po_saves_and_refuses(self):
        page = self._page()
        store = self._store()
        vendor = party_book.save_party(store, {"kind": "vendor", "name": "Synthetic Supply"})
        item = inventory.create_item(store, item_fields())
        page.refresh()
        po_id = page.do_create_po(item["item_id"], vendor["id"], "5", "2.50", "2026-02-01", "Net 30")
        self.assertEqual(po_id, "PO-0001")
        self.assertIn("Purchase order PO-0001 saved", page.notice.text())
        pos = purchases.list_pos(store)
        self.assertEqual(len(pos), 1)
        self.assertEqual(pos[0]["total"], "12.50")
        self.assertEqual(pos[0]["lines"], [["Synthetic widget (R-1)", "12.50"]])
        before = len(purchases.list_pos(store))
        self.assertIsNone(page.do_create_po(item["item_id"], vendor["id"], "0", "2.50", "2026-02-01"))
        self.assertIn("Quantity", page.notice.text())
        self.assertIsNone(page.do_create_po(item["item_id"], "missing", "1", "2.50", "2026-02-01"))
        self.assertIn("vendor", page.notice.text())
        self.assertEqual(len(purchases.list_pos(store)), before)

    def test_selection_and_dialog_values(self):
        page = self._page()
        store = self._store()
        vendor = party_book.save_party(store, {"kind": "vendor", "name": "Synthetic Supply"})
        item = inventory.create_item(store, item_fields(reorder_point="7"))
        page.refresh()
        page.table.selectRow(0)
        self.assertEqual(page.selected_item_id(), item["item_id"])
        row = page.rows[0]
        dialog = ReorderDialog(row, [vendor])
        self.assertEqual(dialog.values()["vendor_id"], vendor["id"])
        self.assertEqual(dialog.values()["quantity"], "7")
        dialog.unit_cost.setText("1.25")
        dialog.day.setText("2026-03-01")
        dialog.terms.setText("Net 15")
        values = dialog.values()
        self.assertEqual((values["unit_cost"], values["date_text"], values["terms"]),
                         ("1.25", "2026-03-01", "Net 15"))


if __name__ == "__main__":
    unittest.main()
