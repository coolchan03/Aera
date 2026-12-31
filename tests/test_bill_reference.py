"""A vendor's bill number is accepted once per vendor."""
import unittest

import test_sales_and_statements as base
from aera import itemized_documents
from aera.party_book import RecordError
from aera.storage import CompanyStore
from aera.ui import sales, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_same_vendor_number_is_refused(self):
        for name in ("Paper Co", "Ink Co"):
            services.save_party(self.ws, {"kind": "vendor", "name": name})
        paper, ink = (next(p["id"] for p in services.list_parties(self.ws) if p["name"] == n)
                      for n in ("Paper Co", "Ink Co"))
        first = services.create_document(self.ws, "AP", paper, "40.00", "2026-05-01", reference="INV-7")
        with self.assertRaisesRegex(RecordError, first):
            services.create_document(self.ws, "AP", paper, "40.00", "2026-05-02", reference=" inv-7 ")
        services.create_document(self.ws, "AP", ink, "40.00", "2026-05-02", reference="INV-7")
        services.create_document(self.ws, "AP", paper, "40.00", "2026-05-02")
        rows = {r["id"]: r["reference"] for r in services.list_documents(self.ws, "AP")}
        self.assertEqual(rows[first], "INV-7")
        self.assertEqual(sum(1 for r in rows.values() if r), 2)

    def test_itemized_bills_share_the_same_check(self):
        services.save_party(self.ws, {"kind": "vendor", "name": "Paper Co"})
        vendor = next(p["id"] for p in services.list_parties(self.ws) if p["name"] == "Paper Co")
        cost = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        store = CompanyStore(self.ws.path)
        fields = {"kind": "AP", "party_id": vendor, "posted_on": "2026-05-01", "vendor_ref": "A-1",
                  "lines": [{"description": "Paper", "quantity": "1", "unit_price": "9.00", "account_id": cost}]}
        first = itemized_documents.approve_document(store, fields)
        self.assertEqual([r["reference"] for r in services.list_documents(self.ws, "AP")], ["A-1"])
        itemized_documents.approve_document(store, fields, doc_id=first)  # editing it is not a duplicate
        with self.assertRaisesRegex(itemized_documents.ItemizedError, first):
            itemized_documents.approve_document(store, fields)
        with self.assertRaisesRegex(RecordError, first):
            services.create_document(self.ws, "AP", vendor, "9.00", "2026-05-02", reference="a-1")

    def test_the_number_prints_and_can_be_searched(self):
        services.save_party(self.ws, {"kind": "vendor", "name": "Paper Co"})
        vendor = next(p["id"] for p in services.list_parties(self.ws) if p["name"] == "Paper Co")
        made = services.create_document(self.ws, "AP", vendor, "9.00", "2026-05-02", reference="ZX-99")
        printed = services.printed_invoice(self.ws, services.DOCUMENT_CHOICE + made)
        self.assertIn("Vendor's bill number: ZX-99", [row[0] for row in printed.rows])
        self.assertIn(made, " ".join(row[2] for row in sales.search(self.ws, "zx-99")))


if __name__ == "__main__":
    unittest.main()
