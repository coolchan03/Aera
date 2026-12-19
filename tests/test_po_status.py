"""Close and reopen purchase orders; a closed order cannot be converted until reopened."""
import tempfile
import unittest
from pathlib import Path

from aera import party_book, purchases
from aera.company import CompanyService
from aera.company_records import update_group
from aera.postings import read_postings
from aera.purchases import PurchaseError
from aera.records_store import decode_records, encode_records
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


class PoStatusTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic PO Status")
        self.store = CompanyStore(self.path)
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Supplies"})
        self.po = purchases.create_po(self.store, {
            "vendor_id": self.vendor["id"], "date": "2026-03-01", "terms": "Net 30",
            "lines": [["Paper", "10.00"], ["Toner", "5.50"]]})

    def test_close_and_reopen_open_po(self):
        closed = purchases.close_po(self.store, self.po["po_id"])
        self.assertEqual((closed["status"], closed["bill_id"]), ("closed", ""))
        self.assertEqual(purchases.list_pos(self.store)[0]["status"], "closed")
        reopened = purchases.reopen_po(self.store, self.po["po_id"])
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(read_postings(self.store), [])

    def test_refusals_save_nothing(self):
        with self.assertRaises(PurchaseError) as ctx:
            purchases.reopen_po(self.store, self.po["po_id"])
        self.assertIn("not closed", str(ctx.exception))
        purchases.close_po(self.store, self.po["po_id"])
        before = purchases.list_pos(self.store)
        with self.assertRaises(PurchaseError) as ctx:
            purchases.close_po(self.store, self.po["po_id"])
        self.assertIn("already closed", str(ctx.exception))
        self.assertEqual(purchases.list_pos(self.store), before)
        with self.assertRaises(PurchaseError):
            purchases.close_po(self.store, "PO-9999")
        with self.assertRaises(PurchaseError):
            purchases.reopen_po(self.store, "PO-9999")

    def test_closed_po_cannot_be_converted_until_reopened(self):
        purchases.close_po(self.store, self.po["po_id"])
        with self.assertRaises(PurchaseError) as ctx:
            purchases.convert_po_to_bill(self.store, self.po["po_id"])
        self.assertIn("closed", str(ctx.exception))
        self.assertEqual(party_book.list_documents(self.store, "AP"), [])
        self.assertEqual(purchases.list_pos(self.store)[0]["status"], "closed")
        purchases.reopen_po(self.store, self.po["po_id"])
        bill_id = purchases.convert_po_to_bill(self.store, self.po["po_id"])
        self.assertEqual(bill_id, "BILL-0001")
        self.assertEqual(purchases.list_pos(self.store)[0]["status"], "converted")

    def test_converted_po_cannot_be_closed_or_reopened(self):
        purchases.convert_po_to_bill(self.store, self.po["po_id"])
        with self.assertRaises(PurchaseError) as ctx:
            purchases.close_po(self.store, self.po["po_id"])
        self.assertIn("already converted to BILL-0001", str(ctx.exception))
        with self.assertRaises(PurchaseError) as ctx:
            purchases.reopen_po(self.store, self.po["po_id"])
        self.assertIn("already converted to BILL-0001", str(ctx.exception))
        self.assertEqual(purchases.list_pos(self.store)[0]["status"], "converted")

    def test_round_trip_and_damaged_status(self):
        purchases.close_po(self.store, self.po["po_id"])
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["purchases"], state["purchases"])
        self.assertEqual(encode_records(decode_records(text)), text)
        bad = load_state(self.store)
        bad["purchases"]["purchase_orders"][0]["status"] = "cancelled"
        self.store.save_records(encode_records(bad))
        with self.assertRaises(PurchaseError):
            purchases.list_pos(self.store)


if __name__ == "__main__":
    unittest.main()
