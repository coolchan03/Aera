"""Inventory items and weighted-average stock movements saved in the company file (records group
"inventory"). Synthetic data only. The module records stock quantities and cost amounts; it does
not post to the ledger."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from aera import inventory
from aera.company_records import load_state
from aera.inventory import InventoryError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore


def item_fields(**overrides):
    fields = {"sku": "SKU-1", "name": "Synthetic widget", "kind": "product",
              "sale_account_id": "sale-acct", "purchase_account_id": "stock-acct",
              "track_stock": True, "reorder_point": "0"}
    fields.update(overrides)
    return fields


class InventoryStoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")

    def records(self):
        return self.store.load_records()


class ItemTests(InventoryStoreCase):
    def test_no_saved_items_is_an_empty_list(self):
        self.assertEqual(inventory.list_items(self.store), [])
        self.assertEqual(inventory.totals(inventory.list_items(self.store)),
                         {"value": Decimal("0.00"), "count": 0, "below_reorder": 0})

    def test_create_product_defaults_and_view(self):
        saved = inventory.create_item(self.store, item_fields(reorder_point="5"))
        self.assertEqual(saved["kind"], "product")
        self.assertTrue(saved["track_stock"])
        self.assertEqual(saved["on_hand"], "0")
        self.assertEqual(saved["average_cost"], "0.000000")
        self.assertEqual(saved["stock_value"], "0.00")
        self.assertTrue(saved["below_reorder"])
        listed = inventory.list_items(self.store)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["name"], "Synthetic widget")
        self.assertEqual(listed[0]["item_id"], saved["item_id"])

    def test_create_service_item_needs_no_purchase_account(self):
        saved = inventory.create_item(self.store, item_fields(
            sku="SVC-1", name="Synthetic advice", kind="service", purchase_account_id="", track_stock=False))
        self.assertEqual(saved["kind"], "service")
        self.assertFalse(saved["track_stock"])
        self.assertEqual(saved["stock_value"], "0.00")
        self.assertFalse(saved["below_reorder"])
        self.assertEqual(saved["movements"], ())

    def test_refusals_save_nothing(self):
        cases = [
            item_fields(name=""),
            item_fields(name="x" * 201),
            item_fields(sku="x" * 41),
            item_fields(sale_account_id=""),
            item_fields(purchase_account_id=""),
            item_fields(kind="service", track_stock=True),
            item_fields(kind="thing"),
            item_fields(track_stock="yes"),
            item_fields(reorder_point="-1"),
            item_fields(reorder_point="abc"),
            item_fields(reorder_point="1.1234567"),
            item_fields(on_hand="5"),
            item_fields(average_cost="2.00"),
            item_fields(movements=[]),
        ]
        before = self.records()
        for index, fields in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(InventoryError):
                    inventory.create_item(self.store, fields)
        self.assertEqual(self.records(), before)

    def test_duplicate_id_and_sku_are_refused_case_insensitively(self):
        inventory.create_item(self.store, item_fields(sku="Widget-A", item_id="item-1"))
        with self.assertRaises(InventoryError):
            inventory.create_item(self.store, item_fields(sku="Other", item_id="item-1"))
        with self.assertRaises(InventoryError):
            inventory.create_item(self.store, item_fields(sku="widget-a"))
        inventory.create_item(self.store, item_fields(sku="", name="No SKU one"))
        inventory.create_item(self.store, item_fields(sku="", name="No SKU two"))
        self.assertEqual(len(inventory.list_items(self.store)), 3)

    def test_update_edits_descriptive_fields_only(self):
        saved = inventory.create_item(self.store, item_fields())
        updated = inventory.update_item(self.store, saved["item_id"], {"name": "Renamed widget", "sku": "NEW-1",
                                                                       "reorder_point": "3.5"})
        self.assertEqual(updated["name"], "Renamed widget")
        self.assertEqual(updated["sku"], "NEW-1")
        self.assertEqual(updated["reorder_point"], "3.5")
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, saved["item_id"], {"on_hand": "10"})
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, saved["item_id"], {"average_cost": "1.00"})
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, saved["item_id"], {"movements": []})
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, saved["item_id"], {"unknown": "x"})
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, "missing", {"name": "x"})
        other = inventory.create_item(self.store, item_fields(sku="OTHER-1", name="Other"))
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, other["item_id"], {"sku": "new-1"})
        self.assertEqual(inventory.list_items(self.store)[0]["name"], "Renamed widget")

    def test_update_sku_duplicate_refused_and_nothing_saved(self):
        first = inventory.create_item(self.store, item_fields(sku="AAA"))
        second = inventory.create_item(self.store, item_fields(sku="BBB", name="Second"))
        before = self.records()
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, second["item_id"], {"sku": "aaa"})
        self.assertEqual(self.records(), before)
        same = inventory.update_item(self.store, first["item_id"], {"sku": "aaa"})
        self.assertEqual(same["sku"], "aaa")

    def test_kind_cannot_change_with_movements_but_can_without(self):
        plain = inventory.create_item(self.store, item_fields(sku="PLAIN"))
        changed = inventory.update_item(self.store, plain["item_id"],
                                        {"kind": "service", "track_stock": False, "purchase_account_id": ""})
        self.assertEqual(changed["kind"], "service")
        stocked = inventory.create_item(self.store, item_fields(sku="STOCK"))
        inventory.receive_stock(self.store, stocked["item_id"], "2", "5.00", "2026-01-02")
        before = self.records()
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, stocked["item_id"],
                                  {"kind": "service", "track_stock": False, "purchase_account_id": ""})
        with self.assertRaises(InventoryError):
            inventory.update_item(self.store, stocked["item_id"], {"track_stock": False})
        self.assertEqual(self.records(), before)

    def test_delete_refused_with_movements_and_allowed_without(self):
        saved = inventory.create_item(self.store, item_fields())
        removed = inventory.delete_item(self.store, saved["item_id"])
        self.assertEqual(removed["name"], "Synthetic widget")
        self.assertEqual(inventory.list_items(self.store), [])
        with self.assertRaises(InventoryError):
            inventory.delete_item(self.store, saved["item_id"])
        stocked = inventory.create_item(self.store, item_fields(sku="STOCK"))
        inventory.receive_stock(self.store, stocked["item_id"], "1", "1.00", "2026-01-02")
        before = self.records()
        with self.assertRaises(InventoryError):
            inventory.delete_item(self.store, stocked["item_id"])
        self.assertEqual(self.records(), before)
        self.assertEqual(len(inventory.list_items(self.store)), 1)


class MovementTests(InventoryStoreCase):
    def setUp(self):
        super().setUp()
        self.item = inventory.create_item(self.store, item_fields(reorder_point="5"))
        self.item_id = self.item["item_id"]

    def test_weighted_average_receive_issue_and_history(self):
        first = inventory.receive_stock(self.store, self.item_id, "10", "2.00", "2026-01-05", reference="PO-1")
        self.assertEqual((first["on_hand"], first["average_cost"], first["stock_value"]),
                         ("10", "2.000000", "20.00"))
        self.assertFalse(first["below_reorder"])
        self.assertEqual(first["movements"][0], {
            "date": "2026-01-05", "type": "receive", "quantity": "10", "unit_cost": "2.000000",
            "reference": "PO-1", "value_change": "20.00", "memo": ""})
        second = inventory.receive_stock(self.store, self.item_id, "5", "3.50", "2026-01-06")
        self.assertEqual((second["on_hand"], second["average_cost"], second["stock_value"]),
                         ("15", "2.500000", "37.50"))
        self.assertEqual(second["movements"][1]["value_change"], "17.50")
        issued = inventory.issue_stock(self.store, self.item_id, "4", "2026-01-07", reference="SALE-1")
        self.assertEqual((issued["on_hand"], issued["average_cost"], issued["stock_value"]),
                         ("11", "2.500000", "27.50"))
        self.assertEqual(issued["movements"][2], {
            "date": "2026-01-07", "type": "issue", "quantity": "-4", "unit_cost": "",
            "reference": "SALE-1", "value_change": "-10.00", "memo": ""})
        history = inventory.item_history(issued)
        self.assertEqual([m["type"] for m in history], ["receive", "receive", "issue"])
        self.assertEqual([m["date"] for m in history], ["2026-01-05", "2026-01-06", "2026-01-07"])

    def test_average_cost_rounds_to_six_places_and_issue_to_cents(self):
        inventory.receive_stock(self.store, self.item_id, "1", "1.00", "2026-01-05")
        blended = inventory.receive_stock(self.store, self.item_id, "2", "2.00", "2026-01-06")
        self.assertEqual(blended["on_hand"], "3")
        self.assertEqual(blended["average_cost"], "1.666667")
        issued = inventory.issue_stock(self.store, self.item_id, "1", "2026-01-07")
        self.assertEqual(issued["movements"][-1]["value_change"], "-1.67")
        self.assertEqual(issued["average_cost"], "1.666667")
        self.assertEqual(issued["on_hand"], "2")
        self.assertEqual(issued["stock_value"], "3.33")

    def test_fractional_quantities_are_kept_exact(self):
        received = inventory.receive_stock(self.store, self.item_id, "2.5", "4.00", "2026-01-05")
        self.assertEqual((received["on_hand"], received["stock_value"]), ("2.5", "10.00"))
        issued = inventory.issue_stock(self.store, self.item_id, "1.25", "2026-01-06")
        self.assertEqual((issued["on_hand"], issued["stock_value"]), ("1.25", "5.00"))

    def test_refusals_save_nothing(self):
        inventory.receive_stock(self.store, self.item_id, "3", "2.00", "2026-01-05")
        before = self.records()
        calls = [
            lambda: inventory.receive_stock(self.store, self.item_id, "0", "2.00", "2026-01-05"),
            lambda: inventory.receive_stock(self.store, self.item_id, "-1", "2.00", "2026-01-05"),
            lambda: inventory.receive_stock(self.store, self.item_id, "1", "-2.00", "2026-01-05"),
            lambda: inventory.receive_stock(self.store, self.item_id, "1", "2.00", "05/01/2026"),
            lambda: inventory.receive_stock(self.store, "missing", "1", "2.00", "2026-01-05"),
            lambda: inventory.issue_stock(self.store, self.item_id, "4", "2026-01-05"),
            lambda: inventory.issue_stock(self.store, self.item_id, "0", "2026-01-05"),
            lambda: inventory.issue_stock(self.store, self.item_id, "-1", "2026-01-05"),
            lambda: inventory.issue_stock(self.store, "missing", "1", "2026-01-05"),
        ]
        for index, call in enumerate(calls):
            with self.subTest(case=index):
                with self.assertRaises(InventoryError):
                    call()
        self.assertEqual(self.records(), before)

    def test_adjust_up_and_down_at_average_cost(self):
        inventory.receive_stock(self.store, self.item_id, "10", "2.50", "2026-01-05")
        down = inventory.adjust_stock(self.store, self.item_id, "7", "2026-01-31", "Physical count")
        self.assertEqual((down["on_hand"], down["average_cost"], down["stock_value"]), ("7", "2.500000", "17.50"))
        self.assertEqual(down["movements"][-1], {
            "date": "2026-01-31", "type": "adjust", "quantity": "-3", "unit_cost": "",
            "reference": "Physical count", "value_change": "-7.50", "memo": ""})
        up = inventory.adjust_stock(self.store, self.item_id, "10", "2026-02-01", "Found stock")
        self.assertEqual((up["on_hand"], up["stock_value"]), ("10", "25.00"))
        self.assertEqual(up["movements"][-1]["quantity"], "3")
        self.assertEqual(up["movements"][-1]["value_change"], "7.50")

    def test_adjust_refusals_and_zero_cost_adjustment(self):
        inventory.receive_stock(self.store, self.item_id, "5", "0.00", "2026-01-05")
        adjusted = inventory.adjust_stock(self.store, self.item_id, "3", "2026-01-31", "Count")
        self.assertEqual((adjusted["on_hand"], adjusted["stock_value"]), ("3", "0.00"))
        self.assertEqual(adjusted["movements"][-1]["value_change"], "0.00")
        before = self.records()
        cases = [
            lambda: inventory.adjust_stock(self.store, self.item_id, "3", "2026-02-01", "No change"),
            lambda: inventory.adjust_stock(self.store, self.item_id, "-1", "2026-02-01", "Bad count"),
            lambda: inventory.adjust_stock(self.store, self.item_id, "4", "2026-02-01", ""),
            lambda: inventory.adjust_stock(self.store, self.item_id, "4", "2026-02-01", "   "),
            lambda: inventory.adjust_stock(self.store, self.item_id, "4", "bad-date", "Count"),
            lambda: inventory.adjust_stock(self.store, "missing", "4", "2026-02-01", "Count"),
        ]
        for index, call in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(InventoryError):
                    call()
        self.assertEqual(self.records(), before)

    def test_service_and_untracked_items_refuse_stock_movements(self):
        service = inventory.create_item(self.store, item_fields(
            sku="SVC", kind="service", purchase_account_id="", track_stock=False))
        untracked = inventory.create_item(self.store, item_fields(
            sku="NOSTOCK", track_stock=False, purchase_account_id="cost-acct"))
        before = self.records()
        for item_id in (service["item_id"], untracked["item_id"]):
            for call in (lambda i=item_id: inventory.receive_stock(self.store, i, "1", "1.00", "2026-01-05"),
                         lambda i=item_id: inventory.issue_stock(self.store, i, "1", "2026-01-05"),
                         lambda i=item_id: inventory.adjust_stock(self.store, i, "1", "2026-01-05", "Count")):
                with self.subTest(item=item_id):
                    with self.assertRaises(InventoryError):
                        call()
        self.assertEqual(self.records(), before)

    def test_sale_cost_uses_average_without_changing_stock(self):
        inventory.receive_stock(self.store, self.item_id, "10", "2.50", "2026-01-05")
        service = inventory.create_item(self.store, item_fields(
            sku="SVC", kind="service", purchase_account_id="", track_stock=False))
        item = next(i for i in inventory.list_items(self.store) if i["item_id"] == self.item_id)
        before = self.records()
        self.assertEqual(inventory.sale_cost(item, "4"), Decimal("10.00"))
        self.assertEqual(inventory.sale_cost(item, 1), Decimal("2.50"))
        for quantity in ("11", "0", "-1", "abc"):
            with self.subTest(quantity=quantity):
                with self.assertRaises(InventoryError):
                    inventory.sale_cost(item, quantity)
        with self.assertRaises(InventoryError):
            inventory.sale_cost(service, "1")
        self.assertEqual(self.records(), before)
        self.assertEqual(inventory.list_items(self.store)[0]["on_hand"], "10")

    def test_totals_and_below_reorder(self):
        first = self.item_id
        inventory.receive_stock(self.store, first, "10", "2.00", "2026-01-05")  # value 20.00, reorder at 5 -> OK
        second = inventory.create_item(self.store, item_fields(sku="LOW", name="Low stock", reorder_point="5"))
        inventory.receive_stock(self.store, second["item_id"], "2", "3.00", "2026-01-05")  # value 6.00, below
        service = inventory.create_item(self.store, item_fields(
            sku="SVC", kind="service", purchase_account_id="", track_stock=False, reorder_point="9"))
        items = inventory.list_items(self.store)
        self.assertEqual(inventory.totals(items), {"value": Decimal("26.00"), "count": 3, "below_reorder": 1})
        by_id = {item["item_id"]: item for item in items}
        self.assertFalse(inventory.below_reorder(by_id[first]))
        self.assertTrue(inventory.below_reorder(by_id[second["item_id"]]))
        self.assertFalse(inventory.below_reorder(by_id[service["item_id"]]))


class StorageTests(InventoryStoreCase):
    def test_records_round_trip_keeps_items_identical(self):
        saved = inventory.create_item(self.store, item_fields())
        inventory.receive_stock(self.store, saved["item_id"], "2", "1.00", "2026-01-05", memo="First lot")
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["inventory"], state["inventory"])
        self.assertEqual(encode_records(decode_records(text)), text)
        reopened = inventory.list_items(CompanyStore(self.path))
        self.assertEqual(len(reopened), 1)
        self.assertEqual(reopened[0]["movements"], inventory.item_history(reopened[0]))
        self.assertEqual(reopened[0]["stock_value"], "2.00")

    def test_damaged_saved_items_are_refused(self):
        saved = inventory.create_item(self.store, item_fields())
        inventory.receive_stock(self.store, saved["item_id"], "2", "1.00", "2026-01-05")
        state = load_state(self.store)
        tampers = []

        mismatch = load_state(self.store)
        mismatch["inventory"][0]["on_hand"] = "99"
        tampers.append(mismatch)

        bad_type = load_state(self.store)
        bad_type["inventory"][0]["movements"][0]["type"] = "stolen"
        tampers.append(bad_type)

        extra = load_state(self.store)
        extra["inventory"][0]["extra"] = True
        tampers.append(extra)

        negative_run = load_state(self.store)
        negative_run["inventory"][0]["movements"].insert(
            0, {"date": "2026-01-04", "type": "issue", "quantity": "-5", "unit_cost": "",
                "reference": "", "value_change": "-5.00", "memo": ""})
        negative_run["inventory"][0]["on_hand"] = "-3"
        tampers.append(negative_run)

        for index, damaged in enumerate(tampers):
            with self.subTest(case=index):
                self.store.save_records(encode_records(damaged))
                with self.assertRaises(InventoryError):
                    inventory.list_items(self.store)
        # restore good data for the parent state
        self.store.save_records(encode_records(state))
        self.assertEqual(len(inventory.list_items(self.store)), 1)

    def test_duplicate_saved_sku_and_id_are_refused(self):
        saved = inventory.create_item(self.store, item_fields(sku="ONE"))
        state = load_state(self.store)
        duplicate = load_state(self.store)
        copy = dict(duplicate["inventory"][0], item_id="copy-id", sku="one")
        duplicate["inventory"].append(copy)
        self.store.save_records(encode_records(duplicate))
        with self.assertRaises(InventoryError):
            inventory.list_items(self.store)
        same_id = load_state(self.store)
        same_id["inventory"].append(dict(same_id["inventory"][0], sku="TWO"))
        self.store.save_records(encode_records(same_id))
        with self.assertRaises(InventoryError):
            inventory.list_items(self.store)
        self.store.save_records(encode_records(state))
        self.assertEqual(inventory.list_items(self.store)[0]["item_id"], saved["item_id"])


if __name__ == "__main__":
    unittest.main()
