"""Low-stock reorder report and purchase order creation. Synthetic fixtures only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import inventory, party_book, purchases, reorder
from aera.inventory import InventoryError
from aera.reorder import ReorderError
from aera.storage import CompanyStore


def item_fields(**overrides):
    fields = {"sku": "SKU-1", "name": "Synthetic widget", "kind": "product",
              "sale_account_id": "sale-acct", "purchase_account_id": "stock-acct",
              "track_stock": True, "reorder_point": "0"}
    fields.update(overrides)
    return fields


class ReorderTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Supplies"})
        self.customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Buyer"})

    def _item(self, **overrides):
        return inventory.create_item(self.store, item_fields(**overrides))

    def test_low_stock_only_below_reorder_and_sorted(self):
        # below: reorder 10, on hand 0 -> shortfall 10
        a = self._item(sku="A-1", name="Alpha", reorder_point="10")
        # above: receives 12, reorder 5 -> not listed
        b = self._item(sku="B-1", name="Beta", reorder_point="5")
        inventory.receive_stock(self.store, b["item_id"], "12", "1.00", "2026-01-05")
        # equal: on hand 4, reorder 4 -> not below
        c = self._item(sku="C-1", name="Gamma", reorder_point="4")
        inventory.receive_stock(self.store, c["item_id"], "4", "1.00", "2026-01-05")
        # below with smaller shortfall 2.5, and a higher cost
        d = self._item(sku="D-1", name="Delta", reorder_point="5")
        inventory.receive_stock(self.store, d["item_id"], "2.5", "4.00", "2026-01-06")
        # untracked service item is skipped even when below_reorder is always false
        self._item(sku="S-1", name="Service", kind="service", purchase_account_id="", track_stock=False)
        rows = reorder.low_stock(self.store)
        self.assertEqual([row["item_id"] for row in rows], [a["item_id"], d["item_id"]])
        first, second = rows
        self.assertEqual((first["sku"], first["name"]), ("A-1", "Alpha"))
        self.assertEqual((first["on_hand"], first["reorder_point"], first["shortfall"]),
                         (D("0"), D("10"), D("10")))
        self.assertEqual((second["on_hand"], second["shortfall"]), (D("2.5"), D("2.5")))
        self.assertEqual(second["average_cost"], D("4.000000"))
        self.assertEqual(second["stock_value"], D("10.00"))

    def test_tie_break_by_name_casefold(self):
        b = self._item(sku="T-2", name="beta", reorder_point="3")
        a = self._item(sku="T-1", name="Alpha", reorder_point="3")
        rows = reorder.low_stock(self.store)
        self.assertEqual([row["item_id"] for row in rows], [a["item_id"], b["item_id"]])

    def test_empty_report_when_nothing_below(self):
        item = self._item(reorder_point="1")
        self.assertEqual(len(reorder.low_stock(self.store)), 1)
        inventory.receive_stock(self.store, item["item_id"], "1", "2.00", "2026-01-05")
        self.assertEqual(reorder.low_stock(self.store), [])

    def test_damaged_inventory_raises_reorder_error(self):
        self.store.save_records('{"schema_version":1,"inventory":"broken"}')
        with self.assertRaises(ReorderError):
            reorder.low_stock(self.store)
        with self.assertRaises(ReorderError):
            reorder.create_po_for_item(self.store, "x", self.vendor["id"], "1", "1.00", "2026-02-01")

    def test_create_po_for_item_saves_purchase_order(self):
        item = self._item(sku="P-9", name="Synthetic part", reorder_point="4")
        po_id = reorder.create_po_for_item(self.store, item["item_id"], self.vendor["id"], "2.5", "1.99",
                                           "2026-02-01", "Net 30")
        self.assertEqual(po_id, "PO-0001")
        pos = purchases.list_pos(self.store)
        self.assertEqual(len(pos), 1)
        po = pos[0]
        self.assertEqual((po["number"], po["vendor_id"], po["date"], po["status"]),
                         ("PO-0001", self.vendor["id"], "2026-02-01", "open"))
        self.assertEqual(po["total"], "4.98")
        self.assertEqual(po["lines"], [["Synthetic part (P-9)", "4.98"]])
        self.assertEqual(po["terms"], "Net 30")
        self.assertEqual(po["due_on"], "2026-03-03")
        self.assertEqual(po["bill_id"], "")

    def test_create_po_rounding_and_no_sku_label(self):
        item = self._item(sku="", name="Plain widget", reorder_point="1")
        po_id = reorder.create_po_for_item(self.store, item["item_id"], self.vendor["id"], "3", "0.33",
                                           "2026-02-01")
        self.assertEqual(po_id, "PO-0001")
        po = purchases.list_pos(self.store)[0]
        self.assertEqual(po["total"], "0.99")
        self.assertEqual(po["lines"], [["Plain widget", "0.99"]])
        self.assertEqual(po["due_on"], "")

    def test_create_po_refusals_save_nothing(self):
        item = self._item(sku="R-1", name="Synthetic", reorder_point="2")
        service = self._item(sku="SV-1", name="Service", kind="service", purchase_account_id="",
                             track_stock=False)
        cases = [
            ("missing", self.vendor["id"], "1", "1.00", "2026-02-01", ""),
            (item["item_id"], "missing-vendor", "1", "1.00", "2026-02-01", ""),
            (item["item_id"], self.customer["id"], "1", "1.00", "2026-02-01", ""),
            (item["item_id"], "", "1", "1.00", "2026-02-01", ""),
            (service["item_id"], self.vendor["id"], "1", "1.00", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "0", "1.00", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "-1", "1.00", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "abc", "1.00", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "1.1234567", "1.00", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "1", "-1.00", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "1", "1.234", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "1", "0.00", "2026-02-01", ""),
            (item["item_id"], self.vendor["id"], "1", "1.00", "02-01-2026", ""),
            (item["item_id"], self.vendor["id"], "1", "1.00", "2026-02-01", "x" * 101),
            (item["item_id"], self.vendor["id"], "1", "1.00", "2026-02-01", "whenever"),
        ]
        for args in cases:
            with self.assertRaises(ReorderError, msg=args):
                reorder.create_po_for_item(self.store, *args)
        self.assertEqual(purchases.list_pos(self.store), [])

    def test_invalid_terms_from_party_book_are_converted(self):
        item = self._item(reorder_point="1")
        with self.assertRaises(ReorderError):
            reorder.create_po_for_item(self.store, item["item_id"], self.vendor["id"], "1", "1.00",
                                       "2026-02-01", "Due in seven days")
        self.assertEqual(purchases.list_pos(self.store), [])


if __name__ == "__main__":
    unittest.main()
