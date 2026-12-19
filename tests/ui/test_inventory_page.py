import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import entry_service
from aera.ui.inventory_page import (AdjustDialog, InventoryPage, IssueDialog, ItemDialog, ReceiveDialog,
                                    STATUS)
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
DATES = {"date": "2026-01-05"}


def product_fields(sale, purchase, **overrides):
    fields = {"sku": "W-1", "name": "Synthetic widget", "kind": "product",
              "sale_account_id": sale, "purchase_account_id": purchase, "track_stock": True,
              "reorder_point": "5"}
    fields.update(overrides)
    return fields


class InventoryPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def _accounts(self):
        return entry_service.accounts(self.win.workspace)

    def test_page_explains_what_is_saved_and_handles_no_company(self):
        page = InventoryPage(self.win)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("No company is open", page.notice.text())
        self.assertEqual(page.table.rowCount(), 0)
        for label in ("New item...", "Edit item...", "Receive stock...", "Issue stock...",
                      "Adjust count...", "Delete item"):
            self.assertIn(label, page.buttons)

    def test_create_receive_issue_adjust_listed_and_persisted(self):
        self.win.load_demo_company()
        accounts = self._accounts()
        sale, purchase = accounts[0][0], accounts[1][0]
        page = InventoryPage(self.win)
        self.assertTrue(page.status.text().startswith("[DEMO] "))
        item = page.do_create(product_fields(sale, purchase))
        self.assertIsNotNone(item)
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "W-1")
        self.assertEqual(page.table.item(0, 1).text(), "Synthetic widget")
        self.assertEqual(page.table.item(0, 2).text(), "product")
        self.assertEqual(page.table.item(0, 3).text(), "0")
        self.assertEqual(page.table.item(0, 4).text(), "0")
        self.assertEqual(page.table.item(0, 5).text(), "0.00")
        self.assertEqual(page.table.item(0, 6).text(), "5")
        self.assertEqual(page.table.item(0, 7).text(), "Reorder")

        received = page.do_receive(item["item_id"], "10", "2.00", DATES["date"], "PO-1")
        self.assertIsNotNone(received)
        self.assertEqual(page.table.item(0, 3).text(), "10")
        self.assertEqual(page.table.item(0, 4).text(), "2")
        self.assertEqual(page.table.item(0, 5).text(), "20.00")
        self.assertEqual(page.table.item(0, 7).text(), "OK")
        self.assertIn("Stock received", page.notice.text())

        issued = page.do_issue(item["item_id"], "3", "2026-01-06", "SALE-1")
        self.assertIsNotNone(issued)
        self.assertEqual(page.table.item(0, 3).text(), "7")
        self.assertEqual(page.table.item(0, 5).text(), "14.00")
        self.assertIn("Stock issued", page.notice.text())

        adjusted = page.do_adjust(item["item_id"], "4", "2026-01-07", "Physical count")
        self.assertIsNotNone(adjusted)
        self.assertEqual(page.table.item(0, 3).text(), "4")
        self.assertEqual(page.table.item(0, 5).text(), "8.00")
        self.assertEqual(page.table.item(0, 7).text(), "Reorder")
        self.assertIn("Count adjusted", page.notice.text())

        reopened = MainWindow(self.config)
        self.addCleanup(reopened.close)
        reopened.load_demo_company()
        second = InventoryPage(reopened)
        self.assertEqual(second.table.rowCount(), 1)
        self.assertEqual(second.table.item(0, 0).text(), "W-1")
        self.assertEqual(second.table.item(0, 3).text(), "4")
        self.assertEqual(second.table.item(0, 5).text(), "8.00")

        self.assertIsNone(page.do_delete(item["item_id"]))
        self.assertIn("Item not removed", page.notice.text())
        self.assertEqual(page.table.rowCount(), 1)

    def test_refusals_are_shown_and_nothing_is_saved(self):
        self.win.load_demo_company()
        accounts = self._accounts()
        sale, purchase = accounts[0][0], accounts[1][0]
        page = InventoryPage(self.win)
        self.assertIsNone(page.do_create(product_fields(sale, purchase, name="")))
        self.assertIn("Item not saved", page.notice.text())
        self.assertEqual(page.table.rowCount(), 0)

        service = page.do_create(product_fields(sale, "", kind="service", sku="SVC", name="Synthetic advice",
                                               track_stock=False))
        self.assertIsNotNone(service)
        self.assertEqual(page.table.item(0, 2).text(), "service")
        self.assertEqual(page.table.item(0, 7).text(), "OK")
        self.assertIsNone(page.do_receive(service["item_id"], "1", "1.00", DATES["date"]))
        self.assertIn("Stock not received", page.notice.text())
        self.assertIsNone(page.do_issue(service["item_id"], "1", DATES["date"]))
        self.assertIn("Stock not issued", page.notice.text())
        self.assertIsNone(page.do_adjust(service["item_id"], "1", DATES["date"], "Count"))
        self.assertIn("Count not adjusted", page.notice.text())

        product = page.do_create(product_fields(sale, purchase, sku="P-1", name="Product two"))
        self.assertIsNotNone(product)
        self.assertIsNotNone(page.do_receive(product["item_id"], "5", "1.00", DATES["date"]))
        self.assertIsNone(page.do_issue(product["item_id"], "6", DATES["date"]))
        self.assertIn("only 5 are on hand", page.notice.text())
        self.assertIsNone(page.do_adjust(product["item_id"], "5", DATES["date"], "Same count"))
        self.assertIn("Count not adjusted", page.notice.text())
        self.assertIsNone(page.do_adjust(product["item_id"], "4", DATES["date"], ""))
        self.assertIn("Reason is required", page.notice.text())

    def test_update_and_delete_without_movements(self):
        self.win.load_demo_company()
        accounts = self._accounts()
        sale, purchase = accounts[0][0], accounts[1][0]
        page = InventoryPage(self.win)
        item = page.do_create(product_fields(sale, purchase))
        updated = page.do_update(item["item_id"], {"name": "Renamed widget", "sku": "R-2"})
        self.assertIsNotNone(updated)
        self.assertEqual(page.table.item(0, 0).text(), "R-2")
        self.assertEqual(page.table.item(0, 1).text(), "Renamed widget")
        self.assertIn("Item updated", page.notice.text())
        self.assertIsNone(page.do_update(item["item_id"], {"on_hand": "9"}))
        self.assertIn("Item not saved", page.notice.text())
        self.assertIsNotNone(page.do_delete(item["item_id"]))
        self.assertIn("Item removed", page.notice.text())
        self.assertEqual(page.table.rowCount(), 0)

    def test_dialogs_return_their_values(self):
        accounts = [("bank-id", "Synthetic bank", "ASSET"), ("income-id", "Synthetic income", "INCOME")]
        dialog = ItemDialog(accounts)
        self.assertTrue(dialog.track_stock.isEnabled())
        self.assertTrue(dialog.track_stock.isChecked())
        dialog.sku.setText("D-1")
        dialog.name.setText("Dialog item")
        dialog.sale_account.setCurrentIndex(dialog.sale_account.findData("income-id"))
        dialog.purchase_account.setCurrentIndex(dialog.purchase_account.findData("bank-id"))
        dialog.reorder_point.setText("3")
        self.assertEqual(dialog.values(), {
            "sku": "D-1", "name": "Dialog item", "kind": "product", "sale_account_id": "income-id",
            "purchase_account_id": "bank-id", "track_stock": True, "reorder_point": "3",
            "inventory_account_id": "", "cogs_account_id": "", "adjustment_account_id": "",
            "payable_account_id": ""})
        dialog.payable_account.setCurrentIndex(dialog.payable_account.findData("bank-id"))
        self.assertEqual(dialog.values()["payable_account_id"], "bank-id")
        dialog.inventory_account.setCurrentIndex(dialog.inventory_account.findData("bank-id"))
        dialog.cogs_account.setCurrentIndex(dialog.cogs_account.findData("income-id"))
        self.assertEqual(dialog.values()["inventory_account_id"], "bank-id")
        self.assertEqual(dialog.values()["cogs_account_id"], "income-id")
        self.assertEqual(dialog.values()["adjustment_account_id"], "")
        dialog.kind.setCurrentIndex(dialog.kind.findData("service"))
        self.assertFalse(dialog.track_stock.isEnabled())
        self.assertFalse(dialog.track_stock.isChecked())
        self.assertEqual(dialog.values()["kind"], "service")
        self.assertFalse(dialog.values()["track_stock"])

        receive = ReceiveDialog()
        receive.quantity.setText("2")
        receive.unit_cost.setText("1.50")
        receive.date.setText("2026-02-01")
        receive.reference.setText("PO-9")
        self.assertEqual(receive.values(), {"quantity": "2", "unit_cost": "1.50", "date": "2026-02-01",
                                            "reference": "PO-9"})
        issue = IssueDialog()
        issue.quantity.setText("1")
        issue.date.setText("2026-02-02")
        issue.reference.setText("S-1")
        self.assertEqual(issue.values(), {"quantity": "1", "date": "2026-02-02", "reference": "S-1"})
        adjust = AdjustDialog()
        adjust.counted.setText("4")
        adjust.date.setText("2026-02-03")
        adjust.reason.setText("Physical count")
        self.assertEqual(adjust.values(), {"counted": "4", "date": "2026-02-03", "reason": "Physical count"})

    def test_movements_post_when_posting_accounts_are_set(self):
        self.win.load_demo_company()
        accounts = self._accounts()
        sale, purchase = accounts[0][0], accounts[1][0]
        page = InventoryPage(self.win)
        item = page.do_create(product_fields(sale, purchase, sku="POST-1", inventory_account_id=purchase,
                                             cogs_account_id=sale))
        self.assertIsNotNone(item)
        received = page.do_receive(item["item_id"], "10", "2.00", DATES["date"], "PO-1")
        self.assertIsNotNone(received)
        self.assertIn("Posted", page.notice.text())
        self.assertTrue(received["movements"][-1]["posted"])
        issued = page.do_issue(item["item_id"], "2", "2026-01-06")
        self.assertIsNotNone(issued)
        self.assertIn("Posted", page.notice.text())

    def test_item_without_posting_accounts_stays_record_only(self):
        self.win.load_demo_company()
        accounts = self._accounts()
        sale, purchase = accounts[0][0], accounts[1][0]
        page = InventoryPage(self.win)
        item = page.do_create(product_fields(sale, purchase, sku="REC-1"))
        received = page.do_receive(item["item_id"], "3", "1.00", DATES["date"])
        self.assertIsNotNone(received)
        self.assertNotIn("Posted", page.notice.text())
        self.assertNotIn("posted", received["movements"][-1])


if __name__ == "__main__":
    unittest.main()
