"""Receive-stock payable account: a receive credits the item's payable account when it is set.
Synthetic data only: the demo engine stands in for the native engine."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import inventory
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.inventory import InventoryError
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.models import AccountView, BookView
from aera.ui.demo import DemoEngine

STOCK = DemoEngine.BANK
COGS = DemoEngine.INCOME
PAYABLE = "c" * 32  # a third synthetic account for the payable side


class ThreeAccountEngine(DemoEngine):
    """Test double with one more synthetic account so the payable credit side is visible."""

    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView(DemoEngine.BANK, identity, "USD", 100, "BANK"),
            AccountView(DemoEngine.INCOME, identity, "USD", 100, "INCOME"),
            AccountView(PAYABLE, identity, "USD", 100, "LIABILITY"),
        ))


def item_fields(**overrides):
    fields = {"sku": "P-1", "name": "Synthetic payable widget", "kind": "product",
              "sale_account_id": COGS, "purchase_account_id": STOCK, "track_stock": True,
              "reorder_point": "0", "inventory_account_id": STOCK, "cogs_account_id": COGS}
    fields.update(overrides)
    return fields


class InventoryPayableTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(ThreeAccountEngine())
        self.service.create(self.path, name="Synthetic Payable Inventory")
        self.store = CompanyStore(self.path)

    def test_posting_splits_with_payable_account(self):
        record = {"inventory_account_id": "stock", "cogs_account_id": "cogs",
                  "adjustment_account_id": "adj", "payable_account_id": "ap"}
        self.assertEqual(inventory._posting_splits(record, {"type": "receive"}, D("25.00")),
                         (("stock", "25.00"), ("ap", "-25.00")))
        # issues and count adjustments never use the payable account
        self.assertEqual(inventory._posting_splits(record, {"type": "issue"}, D("-10.00")),
                         (("cogs", "10.00"), ("stock", "-10.00")))
        self.assertEqual(inventory._posting_splits(record, {"type": "adjust"}, D("-5.00")),
                         (("adj", "5.00"), ("stock", "-5.00")))
        self.assertEqual(inventory._posting_splits(record, {"type": "adjust"}, D("5.00")),
                         (("stock", "5.00"), ("adj", "-5.00")))

    def test_receive_without_payable_keeps_old_credit_side(self):
        record = {"inventory_account_id": "stock", "cogs_account_id": "cogs",
                  "adjustment_account_id": "adj", "payable_account_id": ""}
        self.assertEqual(inventory._posting_splits(record, {"type": "receive"}, D("25.00")),
                         (("stock", "25.00"), ("adj", "-25.00")))
        old = {"inventory_account_id": "stock", "cogs_account_id": "cogs", "adjustment_account_id": ""}
        self.assertEqual(inventory._posting_splits(old, {"type": "receive"}, D("25.00")),
                         (("stock", "25.00"), ("cogs", "-25.00")))

    def test_receive_posts_debit_inventory_credit_payable(self):
        item = inventory.create_item(self.store, item_fields(payable_account_id=PAYABLE))
        self.assertEqual(item["payable_account_id"], PAYABLE)
        received = inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01", "BILL-1",
                                           service=self.service, actor="tester")
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["splits"], [[STOCK, "25.00"], [PAYABLE, "-25.00"]])
        self.assertIn("Inventory receive: Synthetic payable widget - BILL-1", postings[0]["description"])
        self.assertTrue(received["movements"][-1]["posted"])
        # an issue on the same item still uses COGS, not the payable account
        inventory.issue_stock(self.store, item["item_id"], "4", "2026-02-03", service=self.service)
        postings = read_postings(self.store)
        self.assertEqual(postings[1]["splits"], [[COGS, "10.00"], [STOCK, "-10.00"]])

    def test_payable_account_editable_and_validated(self):
        item = inventory.create_item(self.store, item_fields())
        self.assertEqual(item["payable_account_id"], "")
        updated = inventory.update_item(self.store, item["item_id"], {"payable_account_id": PAYABLE})
        self.assertEqual(updated["payable_account_id"], PAYABLE)
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, item["item_id"], {"payable_account_id": "x" * 129})

    def test_unknown_payable_account_is_refused_and_saves_nothing(self):
        item = inventory.create_item(self.store, item_fields(payable_account_id="f" * 32))
        before = self.store.load_records()
        with self.assertRaises(InventoryError) as ctx:
            inventory.receive_stock(self.store, item["item_id"], "2", "5.00", "2026-02-01", service=self.service)
        self.assertTrue(str(ctx.exception).startswith("Posting refused:"))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self.store.load_records(), before)

    def test_old_item_without_payable_field_loads(self):
        old_record = {"item_id": "old-1", "sku": "OLD", "name": "Old item", "kind": "product",
                      "sale_account_id": "sale", "purchase_account_id": "purchase", "track_stock": True,
                      "reorder_point": "0", "on_hand": "2", "average_cost": "1.500000",
                      "movements": [{"date": "2026-01-05", "type": "receive", "quantity": "2",
                                     "unit_cost": "1.500000", "reference": "", "value_change": "3.00",
                                     "memo": ""}],
                      "inventory_account_id": STOCK, "cogs_account_id": COGS, "adjustment_account_id": ""}
        update_group(self.store, "inventory", list, lambda _old: ([old_record], None))
        loaded = inventory.list_items(self.store)[0]
        self.assertEqual(loaded["payable_account_id"], "")
        # old item with no payable account still posts receive against adjustment/COGS
        inventory.receive_stock(self.store, "old-1", "1", "1.50", "2026-02-01", service=self.service)
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["splits"], [[STOCK, "1.50"], [COGS, "-1.50"]])

    def test_round_trip_with_payable_account(self):
        item = inventory.create_item(self.store, item_fields(payable_account_id=PAYABLE))
        inventory.receive_stock(self.store, item["item_id"], "2", "1.00", "2026-02-01", service=self.service)
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["inventory"], state["inventory"])
        self.assertEqual(encode_records(decode_records(text)), text)
        self.assertEqual(decode_records(text)["inventory"][0]["payable_account_id"], PAYABLE)


if __name__ == "__main__":
    unittest.main()
