import unittest
from types import MappingProxyType

from aera.inventory import InventoryBook, InventoryError


class InventoryTests(unittest.TestCase):
    def test_receipt_and_issue_retain_item_job_and_source_lineage(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        receipt = book.receive("move-1", "item-1", "10", "5.00", "purchase-1", job_id="job-1")
        self.assertEqual(receipt["quantity_on_hand"], "10")
        issue = book.issue("move-2", "item-1", "3", "issue-1", job_id="job-1")
        self.assertEqual(issue["quantity_on_hand"], "7")
        self.assertEqual(issue["job_id"], "job-1")
        self.assertEqual(book.items[0]["quantity_on_hand"], "7")
        self.assertEqual(book.movements[1]["source_id"], "issue-1")

    def test_issue_cannot_create_negative_stock_or_reuse_source(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.receive("move-1", "item-1", "2", "5.00", "purchase-1")
        with self.assertRaises(InventoryError):
            book.issue("move-2", "item-1", "3", "issue-1")
        with self.assertRaises(InventoryError):
            book.receive("move-3", "item-1", "1", "5.00", "purchase-1")

    def test_job_summary_reports_issued_quantity_and_receipt_cost(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.receive("move-1", "item-1", "10", "5.00", "purchase-1", job_id="job-1")
        book.issue("move-2", "item-1", "3", "issue-1", job_id="job-1")
        summary = book.job_summary("job-1")
        self.assertEqual(summary["issued_quantity"], "3")
        self.assertEqual(summary["receipt_cost"], "50.00")
        self.assertEqual(summary["issued_cost"], "15.00")
        self.assertIsInstance(summary, MappingProxyType)
        with self.assertRaises(TypeError):
            summary["items"]["item-1"]["issued_cost"] = "tampered"
        self.assertEqual(summary["movement_count"], 2)
        self.assertEqual(summary["items"]["item-1"],
                         {"issued_quantity": "3", "receipt_cost": "50.00", "issued_cost": "15.00"})

    def test_job_summary_separates_multiple_items(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.add_item("item-2", "Bolt")
        book.receive("move-1", "item-1", "2", "5.00", "purchase-1", job_id="job-1")
        book.receive("move-2", "item-2", "4", "2.00", "purchase-2", job_id="job-1")
        book.issue("move-3", "item-2", "1", "issue-1", job_id="job-1")
        summary = book.job_summary("job-1")
        self.assertEqual(summary["items"]["item-1"]["issued_quantity"], "0")
        self.assertEqual(summary["items"]["item-2"]["issued_quantity"], "1")

    def test_fifo_valuation_reports_remaining_layers_and_sources(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        book.receive("move-1", "item-1", "2", "5.00", "purchase-1")
        book.receive("move-2", "item-1", "3", "7.00", "purchase-2")
        book.issue("move-3", "item-1", "1", "issue-1")

        valuation = book.valuation()
        self.assertEqual(valuation["quantity_on_hand"], "4")
        self.assertEqual(valuation["value"], "26.00")
        self.assertEqual(valuation["items"]["item-1"]["value"], "26.00")
        self.assertEqual(valuation["items"]["item-1"]["source_ids"],
                         ("purchase-1", "purchase-2", "issue-1"))
        with self.assertRaises(TypeError):
            valuation["items"]["item-1"]["value"] = "0"

    def test_job_id_must_be_valid_when_supplied(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        with self.assertRaises(InventoryError):
            book.receive("move-1", "item-1", "1", "5.00", "purchase-1", job_id=123)
        with self.assertRaises(InventoryError):
            book.receive("move-2", "item-1", "1", "5.00", "purchase-2", job_id=" ")

    def test_movement_batch_is_atomic(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        with self.assertRaises(InventoryError):
            book.record_batch((
                {"kind": "receipt", "movement_id": "move-1", "item_id": "item-1",
                 "quantity": "2", "unit_cost": "5.00", "source_id": "purchase-1"},
                {"kind": "issue", "movement_id": "move-2", "item_id": "item-1",
                 "quantity": "3", "source_id": "issue-1"},
            ))
        self.assertEqual(book.items[0]["quantity_on_hand"], "0")
        self.assertEqual(book.movements, ())

    def test_movement_batch_supports_receipts_and_issues(self):
        book = InventoryBook()
        book.add_item("item-1", "Widget")
        records = book.record_batch((
            {"kind": "receipt", "movement_id": "move-1", "item_id": "item-1",
             "quantity": "10", "unit_cost": "5.00", "source_id": "purchase-1"},
            {"kind": "issue", "movement_id": "move-2", "item_id": "item-1",
             "quantity": "3", "source_id": "issue-1", "job_id": "job-1"},
        ))
        self.assertEqual(tuple(record["movement_id"] for record in records), ("move-1", "move-2"))
        self.assertEqual(book.items[0]["quantity_on_hand"], "7")


if __name__ == "__main__":
    unittest.main()
