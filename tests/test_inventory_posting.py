"""Optional ledger posting for inventory movements. Synthetic data only: the demo engine stands in
for the native engine. Movements without a service stay record-only; with a service and posting
accounts each non-zero movement posts one balanced journal, and an identical retry adds nothing."""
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
from aera.ui.demo import DemoEngine

STOCK = DemoEngine.BANK      # inventory asset account in the synthetic chart
COGS = DemoEngine.INCOME     # cost of goods sold / adjustment account
UNKNOWN = "f" * 32


def item_fields(**overrides):
    fields = {"sku": "W-1", "name": "Synthetic widget", "kind": "product",
              "sale_account_id": COGS, "purchase_account_id": STOCK, "track_stock": True,
              "reorder_point": "0", "inventory_account_id": STOCK, "cogs_account_id": COGS}
    fields.update(overrides)
    return fields


class InventoryPostingCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Inventory")
        self.store = CompanyStore(self.path)

    def _item(self, **overrides):
        return inventory.create_item(self.store, item_fields(**overrides))

    def _last(self, item_id):
        return inventory.list_items(self.store)[-1] if item_id is None else \
            next(i for i in inventory.list_items(self.store) if i["item_id"] == item_id)


class PostingRulesTests(unittest.TestCase):
    def test_posting_splits_for_each_movement_type(self):
        record = {"inventory_account_id": "stock", "cogs_account_id": "cogs", "adjustment_account_id": ""}
        movement = {"type": "receive"}
        self.assertEqual(inventory._posting_splits(record, movement, D("25.00")),
                         (("stock", "25.00"), ("cogs", "-25.00")))
        self.assertEqual(inventory._posting_splits(record, {"type": "issue"}, D("-10.00")),
                         (("cogs", "10.00"), ("stock", "-10.00")))
        self.assertEqual(inventory._posting_splits(record, {"type": "adjust"}, D("7.50")),
                         (("stock", "7.50"), ("cogs", "-7.50")))
        self.assertEqual(inventory._posting_splits(record, {"type": "adjust"}, D("-7.50")),
                         (("cogs", "7.50"), ("stock", "-7.50")))

    def test_adjustment_account_is_used_when_set(self):
        record = {"inventory_account_id": "stock", "cogs_account_id": "cogs", "adjustment_account_id": "adj"}
        self.assertEqual(inventory._posting_splits(record, {"type": "receive"}, D("5.00")),
                         (("stock", "5.00"), ("adj", "-5.00")))
        self.assertEqual(inventory._posting_splits(record, {"type": "adjust"}, D("-5.00")),
                         (("adj", "5.00"), ("stock", "-5.00")))
        self.assertEqual(inventory._posting_splits(record, {"type": "adjust"}, D("5.00")),
                         (("stock", "5.00"), ("adj", "-5.00")))
        # an issue always uses the COGS account
        self.assertEqual(inventory._posting_splits(record, {"type": "issue"}, D("-5.00")),
                         (("cogs", "5.00"), ("stock", "-5.00")))

    def test_missing_accounts_refuse_with_a_sentence(self):
        for record in ({"inventory_account_id": "", "cogs_account_id": "", "adjustment_account_id": ""},
                       {"inventory_account_id": "stock", "cogs_account_id": "", "adjustment_account_id": ""},
                       {"inventory_account_id": "", "cogs_account_id": "cogs", "adjustment_account_id": "adj"}):
            with self.assertRaises(InventoryError) as ctx:
                inventory._posting_splits(record, {"type": "issue" if record["inventory_account_id"] else "receive"},
                                          D("5.00"))
            self.assertIn("Nothing was saved", str(ctx.exception))


class PostingTests(InventoryPostingCase):
    def test_receive_posts_debit_inventory_credit_cogs(self):
        item = self._item()
        received = inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01",
                                           "PO-1", service=self.service, actor="tester")
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["splits"], [[STOCK, "25.00"], [COGS, "-25.00"]])
        self.assertEqual(postings[0]["posted_on"], "2026-02-01")
        self.assertIn("Inventory receive: Synthetic widget - PO-1", postings[0]["description"])
        movement = received["movements"][-1]
        self.assertTrue(movement["posted"])
        self.assertEqual(movement["command_id"], postings[0]["command_id"])
        self.assertEqual((received["on_hand"], received["stock_value"]), ("10", "25.00"))

    def test_issue_posts_debit_cogs_credit_inventory(self):
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01", service=self.service)
        issued = inventory.issue_stock(self.store, item["item_id"], "4", "2026-02-03", "SALE-1",
                                       service=self.service)
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 2)
        self.assertEqual(postings[1]["splits"], [[COGS, "10.00"], [STOCK, "-10.00"]])
        self.assertEqual(issued["movements"][-1]["value_change"], "-10.00")
        self.assertTrue(issued["movements"][-1]["posted"])

    def test_adjust_up_and_down_post_opposite_journals(self):
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01", service=self.service)
        down = inventory.adjust_stock(self.store, item["item_id"], "7", "2026-02-02", "Physical count",
                                      service=self.service)
        up = inventory.adjust_stock(self.store, item["item_id"], "10", "2026-02-03", "Found stock",
                                    service=self.service)
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 3)
        self.assertEqual(postings[1]["splits"], [[COGS, "7.50"], [STOCK, "-7.50"]])
        self.assertEqual(postings[2]["splits"], [[STOCK, "7.50"], [COGS, "-7.50"]])
        self.assertTrue(down["movements"][-1]["posted"] and up["movements"][-1]["posted"])

    def test_identical_retry_adds_nothing(self):
        item = self._item()
        first = inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01",
                                        service=self.service)
        second = inventory.receive_stock(self.store, item["item_id"], "10", "2.50", "2026-02-01",
                                         service=self.service)
        self.assertEqual(len(read_postings(self.store)), 1)
        self.assertEqual((first["on_hand"], second["on_hand"]), ("10", "10"))
        self.assertEqual(len(inventory.list_items(self.store)[0]["movements"]), 1)

    def test_zero_value_movement_posts_nothing(self):
        item = self._item()
        received = inventory.receive_stock(self.store, item["item_id"], "5", "0.00", "2026-02-01",
                                           service=self.service)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(received["on_hand"], "5")
        self.assertNotIn("posted", received["movements"][-1])
        issued = inventory.issue_stock(self.store, item["item_id"], "2", "2026-02-02", service=self.service)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(issued["on_hand"], "3")

    def test_no_engine_keeps_record_only_behaviour(self):
        item = self._item()
        received = inventory.receive_stock(self.store, item["item_id"], "3", "1.00", "2026-02-01")
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(received["on_hand"], "3")
        self.assertNotIn("posted", received["movements"][-1])
        self.assertEqual(received["movements"][-1]["value_change"], "3.00")

    def test_missing_accounts_with_service_refuse_and_save_nothing(self):
        item = inventory.create_item(self.store, item_fields(inventory_account_id="", cogs_account_id=""))
        before = self.store.load_records()
        with self.assertRaises(InventoryError) as ctx:
            inventory.receive_stock(self.store, item["item_id"], "1", "1.00", "2026-02-01",
                                    service=self.service)
        self.assertIn("before posting stock", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])
        # adjust with a value at cost also refuses when the posting accounts are not set
        inventory.receive_stock(self.store, item["item_id"], "2", "1.00", "2026-02-01")  # record only
        before = self.store.load_records()
        with self.assertRaises(InventoryError) as ctx:
            inventory.adjust_stock(self.store, item["item_id"], "3", "2026-02-02", "Count", service=self.service)
        self.assertIn("before posting stock", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        # a receive can use the adjustment account as its credit side, but an issue always needs COGS
        partial = inventory.create_item(self.store, item_fields(sku="P-2", inventory_account_id=STOCK,
                                                                cogs_account_id="",
                                                                adjustment_account_id=COGS))
        inventory.receive_stock(self.store, partial["item_id"], "2", "1.00", "2026-02-01",
                                service=self.service)
        self.assertEqual(len(read_postings(self.store)), 1)
        before = self.store.load_records()
        with self.assertRaises(InventoryError) as ctx:
            inventory.issue_stock(self.store, partial["item_id"], "1", "2026-02-02", service=self.service)
        self.assertIn("COGS account", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_unknown_account_is_refused_by_the_common_validator(self):
        item = self._item(inventory_account_id=UNKNOWN)
        before = self.store.load_records()
        with self.assertRaises(InventoryError) as ctx:
            inventory.receive_stock(self.store, item["item_id"], "2", "5.00", "2026-02-01", service=self.service)
        self.assertTrue(str(ctx.exception).startswith("Posting refused:"))
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(self._last(item["item_id"])["movements"], ())

    def test_old_saved_item_without_posting_accounts_loads_and_round_trips(self):
        old_record = {"item_id": "old-1", "sku": "OLD", "name": "Old item", "kind": "product",
                      "sale_account_id": "sale", "purchase_account_id": "purchase", "track_stock": True,
                      "reorder_point": "0", "on_hand": "2", "average_cost": "1.500000",
                      "movements": [{"date": "2026-01-05", "type": "receive", "quantity": "2",
                                     "unit_cost": "1.500000", "reference": "", "value_change": "3.00",
                                     "memo": ""}]}
        update_group(self.store, "inventory", list, lambda _old: ([old_record], None))
        items = inventory.list_items(self.store)
        self.assertEqual(len(items), 1)
        loaded = items[0]
        self.assertEqual((loaded["item_id"], loaded["on_hand"], loaded["stock_value"]), ("old-1", "2", "3.00"))
        self.assertEqual((loaded["inventory_account_id"], loaded["cogs_account_id"],
                          loaded["adjustment_account_id"]), ("", "", ""))
        self.assertEqual(loaded["movements"][0].get("posted"), None)
        # old item has no posting accounts: a movement with a service refuses cleanly
        with self.assertRaises(InventoryError):
            inventory.receive_stock(self.store, "old-1", "1", "1.00", "2026-02-01", service=self.service)
        self.assertEqual(len(read_postings(self.store)), 0)
        # new records round trip through the records codec
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "2", "1.00", "2026-02-01", service=self.service)
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["inventory"], state["inventory"])
        self.assertEqual(encode_records(decode_records(text)), text)

    def test_damaged_posting_fields_are_refused(self):
        item = self._item()
        inventory.receive_stock(self.store, item["item_id"], "2", "1.00", "2026-02-01", service=self.service)
        state = load_state(self.store)
        bad = load_state(self.store)
        bad["inventory"][0]["movements"][0]["posted"] = False
        self.store.save_records(encode_records(bad))
        with self.assertRaises(InventoryError):
            inventory.list_items(self.store)
        bad = load_state(self.store)
        bad["inventory"][0]["movements"][0]["command_id"] = ""
        self.store.save_records(encode_records(bad))
        with self.assertRaises(InventoryError):
            inventory.list_items(self.store)
        self.store.save_records(encode_records(state))
        self.assertEqual(len(inventory.list_items(self.store)), 1)

    def test_posting_accounts_editable_after_creation(self):
        item = inventory.create_item(self.store, item_fields(inventory_account_id="", cogs_account_id=""))
        updated = inventory.update_item(self.store, item["item_id"],
                                        {"inventory_account_id": STOCK, "cogs_account_id": COGS,
                                         "adjustment_account_id": ""})
        self.assertEqual((updated["inventory_account_id"], updated["cogs_account_id"]), (STOCK, COGS))
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, item["item_id"], {"cogs_account_id": "x" * 129})


if __name__ == "__main__":
    unittest.main()
