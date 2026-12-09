import tempfile
import unittest
from datetime import date
from unittest.mock import patch
from pathlib import Path
from uuid import uuid4

from aera.ar_ap import ArApBook, SQLiteArApStore
from aera.company import CompanyService
from aera.engine import NativeResult
from aera.inventory import InventoryBook, SQLiteInventoryStore
from aera.models import AccountView, BookView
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

    def test_received_partial_quantities_create_linked_bills_and_cannot_be_billed_twice(self):
        self.receive("receipt-1", "2")
        self.receive("receipt-2", "1")

        bill = self.service.create_bill_from_receipts(
            self.ar, ["receipt-1"], "BILL-1", source_id="bill-source-1")
        next_bill = self.service.create_bill_from_receipts(
            self.ar, ["receipt-2"], "BILL-2", source_id="bill-source-2")

        self.assertEqual((bill.original_amount, next_bill.original_amount), ("8.00", "4.00"))
        self.assertEqual(bill.lines[0]["purchase_receipt_id"], "receipt-1")
        self.assertEqual(bill.lines[0]["po_line_number"], 1)
        with self.assertRaises(PurchaseReceiptError):
            self.service.create_bill_from_receipts(
                self.ar, ["receipt-1"], "BILL-DUP", source_id="bill-source-dup")

    def test_multiple_receipts_can_be_billed_together_and_bill_creation_retry_recovers(self):
        self.receive("receipt-1", "2")
        self.receive("receipt-2", "1")
        with patch.object(self.receipt_store, "complete_bill", side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                self.service.create_bill_from_receipts(
                    self.ar, ["receipt-1", "receipt-2"], "BILL-COMBINED",
                    source_id="bill-source-combined")

        reopened = ArApBook.open(self.ar_store)
        recovered = self.service.create_bill_from_receipts(
            reopened, ["receipt-1", "receipt-2"], "BILL-COMBINED",
            source_id="bill-source-combined")

        self.assertEqual(recovered.original_amount, "12.00")
        self.assertEqual(len(recovered.lines), 2)
        self.assertEqual(len(reopened.documents(kind="bill")), 1)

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

    def test_inventory_receipt_and_matching_bill_clear_inventory_receipt_liability(self):
        class LedgerEngine:
            def __init__(self):
                self.commands = []

            @staticmethod
            def view(metadata):
                identity = metadata["company_id"]
                return BookView(identity, "USD", 100, (
                    AccountView("a" * 32, identity, "USD", 100, "ASSET"),
                    AccountView("b" * 32, identity, "USD", 100, "LIABILITY"),
                    AccountView("c" * 32, identity, "USD", 100, "LIABILITY"),
                ))

            def create(self, profile, template):
                from dataclasses import asdict
                metadata = asdict(profile)
                return NativeResult(b"SYNTHETIC-ONLY", self.view(metadata))

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.view(metadata))

            def post(self, payload, metadata, posting):
                self.commands.append(posting)
                return NativeResult(payload + b"-posted", self.view(metadata), uuid4().hex)

        self.receive("receipt-ledger", "2")
        engine = LedgerEngine()
        company = CompanyService(engine)
        company_path = Path(self.directory.name) / "ledger.aera"
        company_store = company.create(company_path, name="Synthetic receipt ledger")
        from aera.permissions import Role, UserPermissions
        permissions = UserPermissions("synthetic-reviewer", Role.ACCOUNTANT,
                                      (company_store.read().metadata["company_id"],))
        bill = self.service.create_bill_from_receipts(
            self.ar, ["receipt-ledger"], "BILL-RECEIVED", source_id="bill-received-source")
        self.ar.request_document_approval(bill.document_id, "buyer")
        self.ar.approve_document(bill.document_id, "controller")
        with self.assertRaises(ValueError):
            company.post_bill(
                company_path, self.ar, bill.document_id, command_id=str(uuid4()),
                posted_on="2026-12-09", payables_account_id="c" * 32,
                goods_received_account_id="b" * 32,
                purchase_receipt_store=self.receipt_store,
                expected_generation=0, actor="synthetic-reviewer", approved=True,
                permissions=permissions)
        with patch.object(self.receipt_store, "attach_ledger_receipt",
                          side_effect=OSError("simulated post-commit crash")):
            with self.assertRaises(OSError):
                self.service.post_inventory_receipt(
                    company, company_path, "receipt-ledger",
                    inventory_asset_account_id="a" * 32,
                    goods_received_account_id="b" * 32,
                    expected_generation=0, actor="synthetic-reviewer", approved=True,
                    permissions=permissions)
        receipt_evidence = self.service.post_inventory_receipt(
            company, company_path, "receipt-ledger",
            inventory_asset_account_id="a" * 32,
            goods_received_account_id="b" * 32,
            expected_generation=0, actor="synthetic-reviewer", approved=True,
            permissions=permissions)
        bill_receipt = company.post_bill(
            company_path, self.ar, bill.document_id, command_id=str(uuid4()),
            posted_on="2026-12-09", payables_account_id="c" * 32,
            goods_received_account_id="b" * 32,
            purchase_receipt_store=self.receipt_store,
            expected_generation=1, actor="synthetic-reviewer", approved=True,
            permissions=permissions)

        self.assertEqual(receipt_evidence["ledger_posting"]["generation"], 1)
        self.assertEqual(bill_receipt.generation, 2)
        self.assertEqual(tuple((split.account_id, split.value_minor)
                               for split in engine.commands[0].splits),
                         (("a" * 32, 800), ("b" * 32, -800)))
        self.assertEqual(tuple((split.account_id, split.value_minor)
                               for split in engine.commands[1].splits),
                         (("b" * 32, 800), ("c" * 32, -800)))


if __name__ == "__main__":
    unittest.main()
