"""Credit memos on invoices (CM-) and bills (BC-): reduce the open balance, show in rows and history,
refuse over-credit and bad amounts without saving anything. Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import party_book
from aera.company_records import load_state
from aera.party_book import (RecordError, create_document, list_documents, party_history, record_credit)
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore

CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "", "phone": "", "default_terms": "Net 30"}
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}


class CreditMemoTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
        self.store = CompanyStore(path)
        self.cust = party_book.save_party(self.store, CUSTOMER)["id"]
        self.vend = party_book.save_party(self.store, VENDOR)["id"]

    def _row(self, doc_id):
        return next(r for r in list_documents(self.store) if r["id"] == doc_id)

    def test_credit_reduces_invoice_balance_and_shows_in_rows_and_history(self):
        doc = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        result = record_credit(self.store, doc, "40.00", "2026-01-10")
        self.assertTrue(result["credit_id"].startswith("CM-"))
        self.assertEqual(result["amount"], D("40.00"))
        self.assertEqual(result["doc_id"], doc)
        row = self._row(doc)
        self.assertEqual(row["balance"], "60.00")
        self.assertEqual(row["status"], "partial")
        self.assertEqual(row["credits"], [(result["credit_id"], "40.00")])
        history = party_history(self.store, self.cust)
        self.assertEqual(history["credits"], [{"doc_id": doc, "credit_id": result["credit_id"],
                                               "amount": "40.00"}])
        self.assertEqual(history["documents"][0]["balance"], "60.00")

    def test_full_credit_marks_invoice_paid(self):
        doc = create_document(self.store, "AR", self.cust, "75.50", "2026-01-05")
        record_credit(self.store, doc, "75.50")
        row = self._row(doc)
        self.assertEqual(row["balance"], "0.00")
        self.assertEqual(row["status"], "paid")

    def test_credit_cannot_exceed_open_balance_and_saves_nothing(self):
        doc = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        record_credit(self.store, doc, "60.00")
        before = load_state(self.store)["receivables"].to_dict()
        with self.assertRaises(RecordError):
            record_credit(self.store, doc, "40.01")
        after = load_state(self.store)["receivables"].to_dict()
        self.assertEqual(after, before)
        self.assertEqual(self._row(doc)["balance"], "40.00")

    def test_bad_amounts_dates_and_unknown_documents_are_refused(self):
        doc = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        before = load_state(self.store)["receivables"].to_dict()
        for value in ("0", "-5.00", "", "abc", "1.005", "NaN", "Infinity"):
            with self.assertRaises(RecordError, msg=value):
                record_credit(self.store, doc, value)
        with self.assertRaises(RecordError):
            record_credit(self.store, doc, "5.00", "not-a-date")
        with self.assertRaises(RecordError):
            record_credit(self.store, "INV-9999", "5.00")
        self.assertEqual(load_state(self.store)["receivables"].to_dict(), before)

    def test_bill_credit_uses_bc_id_and_shows_in_vendor_history(self):
        bill = create_document(self.store, "AP", self.vend, "200.00", "2026-01-06")
        result = record_credit(self.store, bill, "50.25")
        self.assertTrue(result["credit_id"].startswith("BC-"))
        self.assertEqual(self._row(bill)["balance"], "149.75")
        self.assertEqual(self._row(bill)["status"], "partial")
        history = party_history(self.store, self.vend)
        self.assertEqual(history["credits"][0]["amount"], "50.25")
        self.assertEqual(history["credits"][0]["doc_id"], bill)

    def test_records_round_trip_keeps_credits_identical(self):
        doc = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        record_credit(self.store, doc, "25.00")
        state = load_state(self.store)
        text = encode_records(state)
        restored = decode_records(text)
        self.assertEqual(restored["receivables"].to_dict(), state["receivables"].to_dict())
        self.assertEqual(encode_records(restored), text)


if __name__ == "__main__":
    unittest.main()
