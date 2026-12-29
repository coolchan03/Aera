"""Itemized documents linked to inventory items, and inventory void/reversal.

Controlled ledger double and synthetic data only. Native GnuCash is not tested here.
"""
from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera import arap_posting, inventory, inventory_posting, itemized_documents as docs
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.party_book import RecordError
from aera.ui import entry_service, inventory_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

D = Decimal


class ItemizedInventoryBase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="itemized-inventory-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "Linked.aera"
        self.engine = ControlledLedgerEngine()
        CompanyService(self.engine).create(self.path, name="Synthetic Linked Co")
        self.ws = services.open_company(self.path, self.engine)
        self.store = CompanyStore(self.path)
        self.customer = services.save_party(self.ws, {"kind": "customer", "name": "Synthetic Customer"})["id"]
        self.vendor = services.save_party(self.ws, {"kind": "vendor", "name": "Synthetic Vendor"})["id"]
        chart = {a["name"]: a["account_id"] for a in load_state(self.store)["chart"]["accounts"]}
        assets = chart["Assets"]
        expenses = chart["Expenses"]
        inventory_account = self.ws.service.create_account(
            self.path, command_id=str(uuid4()), name="Inventory", account_type="ASSET", parent_id=assets,
            code="1150", expected_generation=CompanyStore(self.path).read().generation,
            actor="synthetic-test", approved=True).native_transaction_id
        cogs_account = self.ws.service.create_account(
            self.path, command_id=str(uuid4()), name="Cost of goods sold", account_type="EXPENSE",
            parent_id=expenses, code="5110", expected_generation=CompanyStore(self.path).read().generation,
            actor="synthetic-test", approved=True).native_transaction_id
        ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        self.ids = dict(ids)
        self.ids["Inventory"] = inventory_account
        self.ids["CostOfGoodsSold"] = cogs_account
        self.sales = ids["Sales"]
        self.other = ids["Other income"]
        self.materials = ids["Operating expenses"]
        self.office = ids["Office and administration"]
        self.inventory_account = inventory_account
        self.cogs_account = cogs_account
        self.mapping = {"inventory": inventory_account, "cogs": cogs_account, "sales": self.sales,
                        "adjustment": self.office, "payable": ids["Accounts payable"],
                        "receivable": ids["Accounts receivable"], "bank": ids["Operating bank"]}
        inventory_service.save_accounts(self.ws, self.mapping)
        self.item = inventory.InventoryItem("WIDGET", "Test widget", "each")
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00")])
        inventory_service.post_movement(self.ws, "M1")

    def postings(self):
        return read_postings(self.store)

    def links(self):
        return inventory_posting.read_links(self.store)

    def invoice_fields(self, *, number="INV-9001", posted_on="2026-03-01", lines=None):
        return {
            "kind": "AR", "party_id": self.customer, "document_number": number, "posted_on": posted_on,
            "lines": lines if lines is not None else [
                {"description": "Consulting", "quantity": "1", "unit_price": "100.00",
                 "account_id": self.sales},
                {"description": "Widget sale", "quantity": "3", "unit_price": "50.00",
                 "account_id": self.sales, "item_id": "WIDGET"}],
            "discount": "0", "tax_rate": "0", "tax_account": ""}

    def bill_fields(self, *, number="BILL-9001", posted_on="2026-03-05", lines=None):
        return {
            "kind": "AP", "party_id": self.vendor, "document_number": number, "posted_on": posted_on,
            "lines": lines if lines is not None else [
                {"description": "Widgets bought", "quantity": "4", "unit_price": "15.00",
                 "account_id": self.materials, "item_id": "WIDGET"},
                {"description": "Office supplies", "quantity": "1", "unit_price": "10.00",
                 "account_id": self.office}],
            "discount": "5.00", "tax_rate": "0", "tax_account": ""}


class ItemizedInventoryPostingTests(ItemizedInventoryBase):
    def test_item_linked_invoice_posts_cogs_and_inventory_in_one_balanced_entry(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        link = services.post_document(self.ws, doc_id)
        postings = self.postings()
        self.assertEqual(len(postings), 2)
        entry = postings[-1]
        self.assertEqual(sum(D(value) for _account, value in entry["splits"]), D("0"))
        totals = {}
        for account, value in entry["splits"]:
            totals[account] = totals.get(account, D("0")) + D(value)
        self.assertEqual(totals[self.ids["Accounts receivable"]], D("250.00"))
        self.assertEqual(totals[self.sales], D("-250.00"))
        self.assertEqual(totals[self.cogs_account], D("36.00"))
        self.assertEqual(totals[self.inventory_account], D("-36.00"))
        self.assertEqual(totals.get(self.office, D("0")), D("0"))
        found = self.links()
        row = found["DOC:INV-9001:L002"]
        self.assertEqual((row["kind"], row["cogs"], row["inventory_change"], row["revenue"]),
                         ("sale", "36.00", "-36.00", "150.00"))
        self.assertEqual(row["native_transaction_id"], link.native_transaction_id)
        self.assertEqual(row["command_id"], link.command_id)
        self.assertEqual(row["accounts"], {"inventory": self.inventory_account, "cogs": self.cogs_account})
        ledger = inventory_service.item_ledger(self.ws)
        self.assertEqual([(r["movement_id"], r["on_hand"], r["posted"]) for r in ledger],
                         [("M1", "10", True), ("DOC:INV-9001:L002", "7", True)])
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"], report["cogs_ledger"],
                          report["cogs_expected"], report["reconciled"]),
                         ("84.00", "84.00", "36.00", "36.00", True))

        # Posting again returns the saved link and moves nothing twice.
        again = services.post_document(self.ws, doc_id)
        self.assertEqual(again, link)
        self.assertEqual(len(self.postings()), 2)
        self.assertEqual(len(self.links()), 2)
        self.assertTrue(inventory_service.reconcile(self.ws)["reconciled"])

        # A second sale on a later date costs from the remaining layer (7 left at 12.00).
        doc2 = docs.approve_document(self.store, self.invoice_fields(number="INV-9002", posted_on="2026-03-10",
            lines=[{"description": "Widget sale 2", "quantity": "2", "unit_price": "50.00",
                    "account_id": self.sales, "item_id": "WIDGET"}]))
        services.post_document(self.ws, doc2)
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["cogs_ledger"], report["reconciled"]),
                         ("60.00", "60.00", True))

    def test_item_linked_bill_debits_inventory_asset_and_increases_stock(self):
        doc_id = docs.approve_document(self.store, self.bill_fields())
        link = services.post_document(self.ws, doc_id)
        entry = self.postings()[-1]
        self.assertEqual(sum(D(value) for _account, value in entry["splits"]), D("0"))
        totals = {}
        for account, value in entry["splits"]:
            totals[account] = totals.get(account, D("0")) + D(value)
        # 60.00 widget line less its 4.29 discount share = 55.71: debited to Inventory, not expense.
        self.assertEqual(totals[self.inventory_account], D("55.71"))
        self.assertEqual(totals[self.office], D("9.29"))
        self.assertEqual(totals.get(self.materials, D("0")), D("0"))
        self.assertEqual(totals[self.ids["Accounts payable"]], D("-65.00"))
        self.assertEqual(totals.get(self.cogs_account, D("0")), D("0"))
        row = self.links()["DOC:BILL-9001:L001"]
        self.assertEqual((row["kind"], row["inventory_change"], row["cogs"], row["revenue"]),
                         ("purchase", "55.71", "0.00", "0.00"))
        self.assertEqual(row["native_transaction_id"], link.native_transaction_id)
        self.assertNotIn("cogs", row["accounts"])
        ledger = inventory_service.item_ledger(self.ws)
        self.assertEqual([(r["movement_id"], r["on_hand"]) for r in ledger],
                         [("M1", "10"), ("DOC:BILL-9001:L001", "14")])
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"], report["cogs_ledger"],
                          report["cogs_expected"], report["reconciled"]),
                         ("175.71", "175.71", "0.00", "0.00", True))
        # Direct command construction refuses a linked document without an inventory plan.
        doc = arap_posting._document(self.store, doc_id)
        accounts = arap_posting.choose_accounts(self.engine.inspect(self.store.read().native_payload,
                                                                    self.store.read().metadata).book.accounts)
        with self.assertRaisesRegex(arap_posting.ArapPostingError, "names inventory items"):
            arap_posting.document_command(doc, accounts, self.store.read().metadata["company_id"])

    def test_unknown_item_and_inexact_bill_unit_cost_are_refused_at_save(self):
        bad = self.invoice_fields(lines=[{"description": "Widget sale", "quantity": "1", "unit_price": "20.00",
                                          "account_id": self.sales, "item_id": "NOT-AN-ITEM"}])
        with self.assertRaisesRegex(docs.ItemizedError, "not a saved inventory item"):
            docs.approve_document(self.store, bad)
        bad_cost = self.bill_fields(number="BILL-9002", lines=[
            {"description": "Three for ten", "quantity": "3", "unit_price": "3.3333",
             "account_id": self.materials, "item_id": "WIDGET"}])
        with self.assertRaisesRegex(docs.ItemizedError, "not an exact decimal"):
            docs.approve_document(self.store, bad_cost)
        self.assertEqual(services.list_documents(self.ws), [])

    def test_missing_inventory_accounts_refuses_and_posts_nothing(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        def clear(current):
            data = dict(current); data["accounts"] = {}; return data, None
        update_group(self.store, "inventory", dict, clear)
        before = len(self.postings())
        with self.assertRaises(RecordError) as raised:
            services.post_document(self.ws, doc_id)
        self.assertIn("Inventory asset", str(raised.exception))
        self.assertEqual(len(self.postings()), before)
        self.assertNotIn(doc_id, arap_posting.read_links(self.store))
        self.assertNotIn("DOC:INV-9001:L002", self.links())
        self.assertEqual(inventory_service.item_ledger(self.ws)[-1]["posted"], False)

    def test_credit_note_on_item_linked_document_is_refused_and_rolled_back(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        before = len(self.postings())
        with self.assertRaises(RecordError) as raised:
            services.credit_document(self.ws, doc_id, "25.00", "2026-03-12")
        self.assertIn("inventory items", str(raised.exception))
        self.assertEqual(len(self.postings()), before)
        self.assertEqual(load_state(self.store)["receivables"].to_dict()["documents"][0]["credits"], [])

    def test_new_document_cannot_come_before_a_posted_inventory_movement(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        with self.assertRaisesRegex(docs.ItemizedError, "comes on or before posted inventory movement"):
            docs.approve_document(self.store, self.invoice_fields(number="INV-9003", posted_on="2026-02-01",
                lines=[{"description": "Early sale", "quantity": "1", "unit_price": "50.00",
                        "account_id": self.sales, "item_id": "WIDGET"}]))
        # A bill on the same date is still ordered before the posted sale (inbound first) and refused.
        with self.assertRaisesRegex(docs.ItemizedError, "comes on or before posted inventory movement"):
            docs.approve_document(self.store, self.bill_fields(number="BILL-9002", posted_on="2026-03-01"))
        # A later purchase bill after the posted sale date is accepted.
        docs.approve_document(self.store, self.bill_fields(number="BILL-9003", posted_on="2026-03-02"))

    def test_document_movement_cannot_be_posted_separately(self):
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "posted with that document"):
            inventory_service.post_movement(self.ws, "DOC:INV-9001:L002")
        # An unposted earlier document blocks a manual movement that comes after it.
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00"),
            inventory.Movement("M9", "WIDGET", date(2026, 3, 20), "sale", "1")])
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "Post invoice INV-9001 first"):
            inventory_service.post_movement(self.ws, "M9", unit_price="25.00")


class InventoryVoidTests(ItemizedInventoryBase):
    def _manual_sale(self):
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00"),
            inventory.Movement("M2", "WIDGET", date(2026, 2, 1), "sale", "4")])
        sale = inventory_service.post_movement(self.ws, "M2", unit_price="20.00")

    def test_void_last_posted_movement_posts_reversal_and_reconciles(self):
        self._manual_sale()
        before = self.postings()
        self.assertEqual(len(before), 2)
        self.assertEqual(inventory_service.reconcile(self.ws)["inventory_ledger"], "72.00")
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "reason"):
            inventory_service.void_movement(self.ws, "M2", void_on="2026-02-05", reason=" ")
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "before the movement date"):
            inventory_service.void_movement(self.ws, "M2", void_on="2026-01-01", reason="Too early")
        self.assertEqual(len(self.postings()), 2)

        link = inventory_service.void_movement(self.ws, "M2", void_on="2026-02-05", reason="Customer cancelled")
        self.assertTrue(link["void_native_transaction_id"])
        self.assertEqual((link["voided_on"], link["void_reason"]), ("2026-02-05", "Customer cancelled"))
        postings = self.postings()
        self.assertEqual(len(postings), 3)
        original, reversal = postings[1], postings[2]
        self.assertEqual(reversal["description"], "Void inventory M2: Customer cancelled")
        self.assertEqual(reversal["posted_on"], "2026-02-05")
        self.assertEqual({a: D(v) for a, v in reversal["splits"]},
                         {a: -D(v) for a, v in original["splits"]})
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["inventory_expected"], report["cogs_ledger"],
                          report["cogs_expected"], report["posted_movements"], report["reconciled"]),
                         ("120.00", "120.00", "0.00", "0.00", 1, True))
        ledger = inventory_service.item_ledger(self.ws)
        self.assertEqual([(r["movement_id"], r["on_hand"], r["voided"]) for r in ledger],
                         [("M1", "10", False), ("M2", "10", True)])
        rows = {r["movement_id"]: r for r in inventory_service.posting_rows(self.ws)}
        self.assertEqual((rows["M1"]["status"], rows["M2"]["status"], rows["M2"]["voided_on"]),
                         ("posted native", "voided native", "2026-02-05"))
        self.assertEqual(inventory_posting.ledger_label(self.links()["M2"]),
                         "voided native " + link["void_native_transaction_id"])
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "already voided"):
            inventory_service.void_movement(self.ws, "M2", void_on="2026-02-06", reason="Again")
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "voided and cannot be posted again"):
            inventory_service.post_movement(self.ws, "M2", unit_price="20.00")
        self.assertEqual(len(self.postings()), 3)
        # Saving the same records keeps the voided link and its item lock.
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00"),
            inventory.Movement("M2", "WIDGET", date(2026, 2, 1), "sale", "4")])
        with self.assertRaisesRegex(ValueError, "posted to the ledger and cannot be changed"):
            inventory_service.save_records(self.ws, [self.item], [
                inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00"),
                inventory.Movement("M2", "WIDGET", date(2026, 2, 1), "sale", "5")])

    def test_void_refuses_when_a_later_movement_exists_and_allows_after_removal(self):
        self._manual_sale()
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00"),
            inventory.Movement("M2", "WIDGET", date(2026, 2, 1), "sale", "4"),
            inventory.Movement("M3", "WIDGET", date(2026, 2, 2), "sale", "1")])
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "comes after M2"):
            inventory_service.void_movement(self.ws, "M2", void_on="2026-02-05", reason="Late entry")
        # A later posted movement blocks the earlier void with its own message.
        inventory_service.post_movement(self.ws, "M3", unit_price="20.00")
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "Void the later posted movement M3 first"):
            inventory_service.void_movement(self.ws, "M2", void_on="2026-02-05", reason="Late entry")
        # Voiding M3 (the latest) works; M2 is now the latest posted sale and can be voided after removal of nothing.
        inventory_service.void_movement(self.ws, "M3", void_on="2026-02-06", reason="Wrong count")
        report = inventory_service.reconcile(self.ws)
        self.assertTrue(report["reconciled"], report)
        inventory_service.void_movement(self.ws, "M2", void_on="2026-02-07", reason="Wrong count")
        report = inventory_service.reconcile(self.ws)
        self.assertEqual((report["inventory_ledger"], report["cogs_ledger"], report["reconciled"]),
                         ("120.00", "0.00", True))

    def test_unposted_and_document_movements_cannot_be_voided(self):
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "not in the saved inventory list"):
            inventory_service.void_movement(self.ws, "M1_DOES_NOT_EXIST", void_on="2026-02-05", reason="x")
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00"),
            inventory.Movement("M5", "WIDGET", date(2026, 2, 3), "purchase", "2", "11.00")])
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "not posted to the ledger"):
            inventory_service.void_movement(self.ws, "M5", void_on="2026-02-05", reason="x")
        inventory_service.save_records(self.ws, [self.item], [
            inventory.Movement("M1", "WIDGET", date(2026, 1, 10), "purchase", "10", "12.00")])
        doc_id = docs.approve_document(self.store, self.invoice_fields())
        services.post_document(self.ws, doc_id)
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "would not reverse"):
            inventory_service.void_movement(self.ws, "DOC:INV-9001:L002", void_on="2026-03-02", reason="x")
        # Latest movement for WIDGET is now the posted invoice line, so the earlier manual purchase cannot be voided.
        with self.assertRaisesRegex(inventory_posting.InventoryPostingError, "Void the later posted movement"):
            inventory_service.void_movement(self.ws, "M1", void_on="2026-03-02", reason="Old stock")
        self.assertEqual(len(self.postings()), 2)


if __name__ == "__main__":
    unittest.main()


class OrderReceiptTests(ItemizedInventoryBase):
    def test_receiving_part_of_a_purchase_order_makes_an_itemized_bill(self):
        from aera.ui.worksheet_logic import OrdersSheet
        data = {"orders": [["PO-1", "purchase order", "Vendor", "100", "", "", ""]],
                "lines": [["PO-1", "WIDGET", "Widgets", self.materials, "5", "20", "", "2"]]}
        sheet = OrdersSheet(self.ws)
        take = sheet.take_lines(data, "PO-1")
        doc_id = sheet.convert_lines(data, "PO-1", data["orders"][0], self.vendor, "AP", take)
        self.assertEqual(load_state(self.store)["receivables"].balance(doc_id), Decimal("40.00"))
        self.assertEqual(data["lines"][0][6:8], ["2", ""])
        self.assertEqual(data["orders"][0][4], "part converted")
