import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from aera.ar_ap import ArApBook, SQLiteArApStore
from aera.inventory import InventoryBook, SQLiteInventoryStore
from aera.purchase_receipts import (
    PurchaseReceiptError, PurchaseReceiptService, SQLitePurchaseReceiptStore,
)


class PurchaseReceiptTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        root = self.directory.name
        self.ar_store = SQLiteArApStore(f"{root}/ar.sqlite")
        self.inventory_store = SQLiteInventoryStore(f"{root}/inventory.sqlite")
        self.receipt_store = SQLitePurchaseReceiptStore(f"{root}/receipts.sqlite")
        self.ar = ArApBook(store=self.ar_store, create=True)
        self.ar.create_itemized_purchase_order(
            "PO-1", "vendor-1", [
                {"item_id": "widget", "description": "Widget", "quantity": "5",
                 "unit_price": "4.00", "source_id": "po-line-1"},
            ], source_id="po-source")
        self.ar.request_document_approval("PO-1", "buyer")
        self.ar.approve_document("PO-1", "manager")
        self.inventory = InventoryBook(store=self.inventory_store, create=True)
        self.inventory.add_item("widget", "Widget")
        self.service = PurchaseReceiptService(self.receipt_store)

    def tearDown(self):
        self.directory.cleanup()

    def receive(self, receipt_id, quantity="2"):
        return self.service.receive(
            self.ar, self.inventory, "PO-1", receipt_id,
            [{"po_line_number": 1, "quantity": quantity}],
            source_id=f"{receipt_id}-source", received_on=date(2026, 12, 9))

    def test_approved_partial_receipts_post_inventory_with_line_cost_and_survive_restart(self):
        first = self.receive("receipt-1", "2")
        second = self.receive("receipt-2", "3")

        inventory = InventoryBook(store=self.inventory_store)
        self.assertEqual(first["status"], "completed")
        self.assertEqual(second["lines"][0]["ordered_quantity"], "5")
        self.assertEqual(inventory.items[0]["quantity_on_hand"], "5")
        self.assertEqual(inventory.valuation()["value"], "20.00")
        self.assertEqual(self.receipt_store.get("receipt-1")["status"], "completed")

    def test_replaying_completed_receipt_is_idempotent_and_changed_retry_conflicts(self):
        first = self.receive("receipt-1", "2")
        duplicate = self.receive("receipt-1", "2")
        self.assertEqual(dict(duplicate), dict(first))
        self.assertEqual(InventoryBook(store=self.inventory_store).items[0]["quantity_on_hand"], "2")
        with self.assertRaises(PurchaseReceiptError):
            self.receive("receipt-1", "1")

    def test_receipt_quantity_cannot_exceed_ordered_balance(self):
        self.receive("receipt-1", "4")
        with self.assertRaises(PurchaseReceiptError):
            self.receive("receipt-2", "2")
        self.assertEqual(InventoryBook(store=self.inventory_store).items[0]["quantity_on_hand"], "4")

    def test_retry_recovers_inventory_posted_before_receipt_finalization(self):
        with patch.object(self.receipt_store, "complete", side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                self.receive("receipt-recover", "2")

        reopened_ar = ArApBook.open(self.ar_store)
        reopened_inventory = InventoryBook(store=self.inventory_store)
        recovered = self.service.receive(
            reopened_ar, reopened_inventory, "PO-1", "receipt-recover",
            [{"po_line_number": 1, "quantity": "2"}],
            source_id="receipt-recover-source", received_on=date(2026, 12, 9))

        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(InventoryBook(store=self.inventory_store).items[0]["quantity_on_hand"], "2")

    def test_receipt_requires_approval_and_durable_ar_and_inventory_books(self):
        unapproved = ArApBook(store=self.ar_store, create=True, book_id="other")
        unapproved.create_itemized_purchase_order(
            "PO-2", "vendor-1", [{"item_id": "widget", "description": "Widget",
                                   "quantity": "1", "unit_price": "4.00",
                                   "source_id": "po2-line"}], source_id="po2-source")
        with self.assertRaises(PurchaseReceiptError):
            self.service.receive(unapproved, self.inventory, "PO-2", "receipt-no-approval",
                                 [{"po_line_number": 1, "quantity": "1"}],
                                 source_id="receipt-no-approval-source",
                                 received_on=date(2026, 12, 9))

        with self.assertRaises(PurchaseReceiptError):
            self.service.receive(ArApBook(), self.inventory, "PO-1", "receipt-memory-ar",
                                 [{"po_line_number": 1, "quantity": "1"}],
                                 source_id="receipt-memory-ar-source",
                                 received_on=date(2026, 12, 9))
        with self.assertRaises(PurchaseReceiptError):
            self.service.receive(self.ar, InventoryBook(), "PO-1", "receipt-memory-inventory",
                                 [{"po_line_number": 1, "quantity": "1"}],
                                 source_id="receipt-memory-inventory-source",
                                 received_on=date(2026, 12, 9))


if __name__ == "__main__":
    unittest.main()
