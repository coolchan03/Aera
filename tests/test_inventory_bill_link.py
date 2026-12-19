"""Create a saved vendor bill from one received stock movement and link it to that movement.
Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import inventory, party_book
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.inventory import InventoryError
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

STOCK = DemoEngine.BANK
COGS = DemoEngine.INCOME


def item_fields(**overrides):
    fields = {"sku": "W-1", "name": "Synthetic widget", "kind": "product",
              "sale_account_id": COGS, "purchase_account_id": STOCK, "track_stock": True,
              "reorder_point": "0", "inventory_account_id": "", "cogs_account_id": ""}
    fields.update(overrides)
    return fields


class InventoryBillLinkTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Inventory Bills")
        self.store = CompanyStore(self.path)
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Supplies",
                                                         "default_terms": "", "address": "", "email": "",
                                                         "phone": ""})
        self.customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Buyer",
                                                           "default_terms": "", "address": "", "email": "",
                                                           "phone": ""})

    def _item(self, **overrides):
        return inventory.create_item(self.store, item_fields(**overrides))

    def _load(self, item_id):
        return next(i for i in inventory.list_items(self.store) if i["item_id"] == item_id)

    def test_create_bill_from_receive_links_movement_and_saves_bill(self):
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01", "PO-9")
        inventory.receive_stock(self.store, item["item_id"], "2", "3.00", "2026-02-05")
        bill_id = inventory.create_bill_for_receive(self.store, item["item_id"], 0, self.vendor["id"])
        self.assertEqual(bill_id, "BILL-0001")
        docs = party_book.list_documents(self.store, "AP")
        self.assertEqual(len(docs), 1)
        doc = docs[0]
        self.assertEqual((doc["id"], doc["party_id"], doc["posted_on"], doc["total"]),
                         ("BILL-0001", self.vendor["id"], "2026-02-01", "25.00"))
        self.assertEqual(len(doc["lines"]), 1)
        self.assertIn("Synthetic widget", doc["lines"][0][0])
        self.assertEqual(doc["lines"][0][1], "25.00")
        loaded = self._load(item["item_id"])
        self.assertEqual(loaded["movements"][0]["bill_id"], "BILL-0001")
        self.assertNotIn("bill_id", loaded["movements"][1])
        self.assertEqual((loaded["on_hand"], loaded["stock_value"]), ("12", "31.00"))
        self.assertEqual(read_postings(self.store), [])
        # second receive can be billed separately
        second = inventory.create_bill_for_receive(self.store, item["item_id"], 1, self.vendor["id"],
                                                   terms="Net 15")
        self.assertEqual(second, "BILL-0002")
        self.assertEqual(self._load(item["item_id"])["movements"][1]["bill_id"], "BILL-0002")
        docs = party_book.list_documents(self.store, "AP")
        self.assertEqual(docs[1]["terms"], "Net 15")

    def test_refusals_save_nothing(self):
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01")
        inventory.issue_stock(self.store, item["item_id"], "1", "2026-02-02")
        inventory.adjust_stock(self.store, item["item_id"], "8", "2026-02-03", "Count")
        before = self.store.load_records()
        for index, vendor in ((1, self.vendor["id"]), (2, self.vendor["id"]), (9, self.vendor["id"]),
                              (0, self.customer["id"]), (0, "missing"), (0, ""), ("0", self.vendor["id"]),
                              (True, self.vendor["id"])):
            with self.assertRaises(InventoryError, msg=(index, vendor)):
                inventory.create_bill_for_receive(self.store, item["item_id"], index, vendor)
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(party_book.list_documents(self.store, "AP"), [])
        # a zero-value receive is refused too
        zero = inventory.create_item(self.store, item_fields(sku="Z-1", name="Zero cost item"))
        inventory.receive_stock(self.store, zero["item_id"], "3", "0.00", "2026-02-01")
        before = self.store.load_records()
        with self.assertRaises(InventoryError) as ctx:
            inventory.create_bill_for_receive(self.store, zero["item_id"], 0, self.vendor["id"])
        self.assertIn("zero-value", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        # double link refused
        inventory.create_bill_for_receive(self.store, item["item_id"], 0, self.vendor["id"])
        before = self.store.load_records()
        with self.assertRaises(InventoryError) as ctx:
            inventory.create_bill_for_receive(self.store, item["item_id"], 0, self.vendor["id"])
        self.assertIn("already linked", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)

    def test_billable_receives_lists_only_unlinked_receives(self):
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01")
        inventory.issue_stock(self.store, item["item_id"], "1", "2026-02-02")
        inventory.receive_stock(self.store, item["item_id"], "2", "3.00", "2026-02-05")
        rows = inventory.billable_receives(self._load(item["item_id"]))
        self.assertEqual([r["index"] for r in rows], [0, 2])
        inventory.create_bill_for_receive(self.store, item["item_id"], 0, self.vendor["id"])
        rows = inventory.billable_receives(self._load(item["item_id"]))
        self.assertEqual([r["index"] for r in rows], [2])

    def test_old_movements_load_and_damaged_bill_links_are_refused(self):
        old_record = {"item_id": "old-1", "sku": "OLD", "name": "Old item", "kind": "product",
                      "sale_account_id": "sale", "purchase_account_id": "purchase", "track_stock": True,
                      "reorder_point": "0", "on_hand": "2", "average_cost": "1.500000",
                      "movements": [{"date": "2026-01-05", "type": "receive", "quantity": "2",
                                     "unit_cost": "1.500000", "reference": "", "value_change": "3.00",
                                     "memo": ""}]}
        update_group(self.store, "inventory", list, lambda _old: ([old_record], None))
        loaded = self._load("old-1")
        self.assertNotIn("bill_id", loaded["movements"][0])
        self.assertEqual(inventory.billable_receives(loaded)[0]["index"], 0)
        # a bill link on an issue movement is damaged data
        bad = dict(old_record)
        bad["movements"] = [{"date": "2026-01-05", "type": "issue", "quantity": "-2",
                             "unit_cost": "", "reference": "", "value_change": "-3.00",
                             "memo": "", "bill_id": "BILL-0001"}]
        bad["on_hand"] = "0"
        update_group(self.store, "inventory", list, lambda _old: ([bad], None))
        with self.assertRaises(InventoryError):
            inventory.list_items(self.store)
        empty = dict(old_record)
        empty["movements"] = [dict(old_record["movements"][0], bill_id="  ")]
        update_group(self.store, "inventory", list, lambda _old: ([empty], None))
        with self.assertRaises(InventoryError):
            inventory.list_items(self.store)

    def test_round_trip_and_receive_after_linking(self):
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01")
        inventory.create_bill_for_receive(self.store, item["item_id"], 0, self.vendor["id"])
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["inventory"], state["inventory"])
        self.assertEqual(encode_records(decode_records(text)), text)
        self.assertEqual(decode_records(text)["inventory"][0]["movements"][0]["bill_id"], "BILL-0001")
        # stock movements keep working after a bill link, including posting ones on a configured item
        inventory.receive_stock(self.store, item["item_id"], "1", "2.00", "2026-02-06")
        self.assertEqual(len(self._load(item["item_id"])["movements"]), 2)
        with self.assertRaises(InventoryError):
            inventory.create_bill_for_receive(self.store, "missing", 0, self.vendor["id"])


if __name__ == "__main__":
    unittest.main()
