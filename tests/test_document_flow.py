"""Document flow: numbers, payment terms and due dates, line items, old records, and posting."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import arap_posting as ap
from aera import party_book
from aera.ar_ap import ReceivablesBook
from aera.company_records import update_group
from aera.party_book import (RecordError, create_document, list_documents, parse_terms, party_history,
                             save_party)
from aera.storage import CompanyStore
from tests.test_arap_posting import FakeService, company as posting_company

CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "", "phone": "", "default_terms": "Net 30"}
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    return CompanyStore(path)


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        self.cust = save_party(self.store, CUSTOMER)["id"]
        self.vend = save_party(self.store, VENDOR)["id"]

    def test_numbers_are_sequential_per_kind_and_stored(self):
        first = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        second = create_document(self.store, "AR", self.cust, "200.00", "2026-01-06")
        bill = create_document(self.store, "AP", self.vend, "50.00", "2026-01-07")
        self.assertEqual((first, second, bill), ("INV-0001", "INV-0002", "BILL-0001"))
        rows = {r["id"]: r for r in list_documents(self.store)}
        self.assertEqual(rows["INV-0001"]["number"], "INV-0001")
        self.assertEqual(rows["INV-0002"]["number"], "INV-0002")
        self.assertEqual(rows["BILL-0001"]["number"], "BILL-0001")
        history = party_history(self.store, self.cust)
        self.assertEqual([d["number"] for d in history["documents"]], ["INV-0001", "INV-0002"])

    def test_blank_terms_use_the_party_default(self):
        create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        row = list_documents(self.store)[0]
        self.assertEqual(row["terms"], "Net 30")
        self.assertEqual(row["due_on"], "2026-02-04")

    def test_terms_parsing(self):
        self.assertEqual(parse_terms("Net 30", "2026-01-05"), ("Net 30", "2026-02-04"))
        self.assertEqual(parse_terms("net 0", "2026-01-05"), ("net 0", "2026-01-05"))
        self.assertEqual(parse_terms("Due on receipt", "2026-01-05"), ("Due on receipt", "2026-01-05"))
        self.assertEqual(parse_terms("10", "2026-01-30"), ("10", "2026-02-09"))
        self.assertEqual(parse_terms("", "2026-01-05"), ("", ""))
        with self.assertRaisesRegex(RecordError, "not understood"):
            parse_terms("on the fifth of never", "2026-01-05")
        with self.assertRaisesRegex(RecordError, "not understood"):
            parse_terms("Net -5", "2026-01-05")

    def test_explicit_terms_due_date_and_lines_are_saved_and_reopen(self):
        doc = create_document(self.store, "AR", self.cust, "1000.00", "2026-01-05",
                              terms="Due on receipt", lines=[("Consulting", "600.00"),
                                                             ("Supplies", "400.00")])
        reopened = CompanyStore(Path(self.folder.name) / "synthetic.aera")
        row = next(r for r in list_documents(reopened) if r["id"] == doc)
        self.assertEqual(row["terms"], "Due on receipt")
        self.assertEqual(row["due_on"], "2026-01-05")
        self.assertEqual(row["lines"], [("Consulting", "600.00"), ("Supplies", "400.00")])
        history = party_history(reopened, self.cust)
        self.assertEqual(history["documents"][0]["lines"],
                         [("Consulting", "600.00"), ("Supplies", "400.00")])
        self.assertEqual(history["documents"][0]["due_on"], "2026-01-05")

    def test_explicit_due_date_overrides_terms_and_must_follow_the_date(self):
        doc = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05", terms="Net 30",
                              due_on="2026-03-01")
        row = next(r for r in list_documents(self.store) if r["id"] == doc)
        self.assertEqual(row["terms"], "Net 30")
        self.assertEqual(row["due_on"], "2026-03-01")
        with self.assertRaisesRegex(RecordError, "cannot be before"):
            create_document(self.store, "AR", self.cust, "100.00", "2026-01-05", due_on="2026-01-04")
        with self.assertRaisesRegex(RecordError, "due date must be YYYY-MM-DD"):
            create_document(self.store, "AR", self.cust, "100.00", "2026-01-05", due_on="01/09/2026")
        self.assertEqual(len(list_documents(self.store)), 1)

    def test_lines_must_add_up_to_the_total_and_refusals_save_nothing(self):
        cases = [
            (dict(lines=[("A", "60.00"), ("B", "30.00")]), "difference 10.00"),
            (dict(lines=[]), "lines are empty"),
            (dict(lines=[("A", "100.00", "extra")]), "each line needs"),
            (dict(lines=[("", "100.00")]), "description must be 1 to 200"),
            (dict(lines=[("A", "-100.00")]), "must not be negative"),
            (dict(lines=[("A", "one hundred")]), "must be a number"),
        ]
        for kwargs, expected in cases:
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(RecordError, expected):
                    create_document(self.store, "AR", self.cust, "100.00", "2026-01-05", **kwargs)
        self.assertEqual(list_documents(self.store), [])

    def test_old_saved_document_without_new_fields_still_loads(self):
        old = {"documents": [{"id": "INV-0001", "kind": "AR", "party": self.cust, "posted_on": "2026-01-05",
                              "total": "100.00", "payments": [], "credits": [], "refunds": []}],
               "fees": []}
        update_group(self.store, "receivables", ReceivablesBook,
                     lambda _book: (ReceivablesBook.from_dict(old), None))
        row = list_documents(self.store)[0]
        self.assertEqual((row["number"], row["terms"], row["due_on"], row["lines"]),
                         ("INV-0001", "", "", []))
        self.assertEqual(party_history(self.store, self.cust)["documents"][0]["number"], "INV-0001")


class PostingWithNewFieldsTests(unittest.TestCase):
    def test_invoice_with_lines_and_terms_posts_the_total_through_the_common_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path, customer, _vendor = posting_company(folder)
            store = CompanyStore(path)
            doc_id = create_document(store, "AR", customer["id"], "150.00", "2026-03-01", terms="Net 30",
                                     lines=[("Labour", "100.00"), ("Parts", "50.00")])
            service = FakeService()
            link = ap.post_document(service, str(path), doc_id, actor="test")
            self.assertTrue(link.native_transaction_id)
            self.assertEqual(len(service.posts), 1)
            command = service.posts[0]
            self.assertEqual(command.description, "Invoice INV-0001")
            self.assertEqual(sorted(s.value for s in command.splits), ["-150.00", "150.00"])
            rows = {r["id"]: r for r in list_documents(store)}
            self.assertIn("posted native", rows[doc_id]["ledger"])


if __name__ == "__main__":
    unittest.main()
