"""Customer and vendor list CSV export and import: round trip, validation and duplicate refusal."""
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aera import party_book
from aera.list_transfer import (HEADER, TransferError, customers_csv, import_parties_csv, parse_parties_csv,
                                vendors_csv)
from aera.storage import CompanyStore

CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way, Suite 2",
            "email": "customer@example.test", "phone": "555-0100", "default_terms": "Net 30"}
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "A \"quoted\" street",
          "email": "", "phone": "", "default_terms": ""}
CSV_TEXT = ("kind,name,address,email,phone,default_terms\n"
            "customer,New Customer,2 New Road,,,Net 15\n")


def new_store(folder):
    path = Path(folder) / f"synthetic-{uuid4().hex}.aera"
    CompanyStore.create(path, {"company_id": "22222222-2222-2222-2222-222222222222"},
                        b"synthetic native bytes")
    return CompanyStore(path)


class ListTransferTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        party_book.save_party(self.store, CUSTOMER)
        party_book.save_party(self.store, VENDOR)

    def test_export_has_header_and_only_the_chosen_kind(self):
        customers = customers_csv(self.store)
        vendors = vendors_csv(self.store)
        self.assertTrue(customers.startswith(",".join(HEADER) + "\n"))
        self.assertIn('customer,Synthetic Customer,"1 Test Way, Suite 2",customer@example.test,555-0100,Net 30',
                      customers)
        self.assertNotIn("Synthetic Vendor", customers)
        self.assertIn('vendor,Synthetic Vendor,"A ""quoted"" street",,,', vendors)
        self.assertNotIn("Synthetic Customer", vendors)

    def test_empty_store_exports_header_only(self):
        empty = new_store(self.folder.name)
        self.assertEqual(customers_csv(empty), ",".join(HEADER) + "\n")

    def test_round_trip_into_an_empty_store_gives_the_same_parties(self):
        other = new_store(self.folder.name)
        saved = import_parties_csv(other, customers_csv(self.store), expected_kind="customers")
        saved += import_parties_csv(other, vendors_csv(self.store), expected_kind="vendors")
        self.assertEqual(len(saved), 2)
        original = party_book.list_parties(self.store)
        copied = party_book.list_parties(other)
        self.assertEqual([(p["kind"], p["name"], p["address"], p["email"], p["phone"], p["default_terms"])
                          for p in copied],
                         [(p["kind"], p["name"], p["address"], p["email"], p["phone"], p["default_terms"])
                          for p in original])

    def test_bytes_with_bom_are_accepted(self):
        rows = parse_parties_csv(("\ufeff" + CSV_TEXT).encode("utf-8"), expected_kind="customer")
        self.assertEqual(rows[0]["name"], "New Customer")

    def test_refusals(self):
        cases = [
            ({"text": ""}, "empty"),
            ({"text": "wrong,header\ncustomer,x,,,,\n"}, "header"),
            ({"text": "kind,name,address,email,phone,default_terms\n"}, "no rows"),
            ({"text": "kind,name,address,email,phone,default_terms\nother,Name,,,,\n"}, "kind"),
            ({"text": "kind,name,address,email,phone,default_terms\nvendor,V,,,,\n", "expected_kind": "customers"},
             "this file imports customer"),
            ({"text": "kind,name,address,email,phone,default_terms\ncustomer,,1 Road,,,\n"}, "name is required"),
            ({"text": "kind,name,address,email,phone,default_terms\ncustomer,Ok,,,,\ncustomer,,,,\n"}, "row 3"),
            ({"text": CSV_TEXT, "limit": 0}, "limit"),
        ]
        for kwargs, expected in cases:
            with self.assertRaises(TransferError) as caught:
                parse_parties_csv(**kwargs)
            self.assertIn(expected, str(caught.exception))

    def test_duplicate_with_existing_party_refuses_whole_import_and_saves_nothing(self):
        text = CSV_TEXT + "customer,Synthetic Customer,3 Road,,,\n"
        before = len(party_book.list_parties(self.store))
        with self.assertRaises(TransferError) as caught:
            import_parties_csv(self.store, text, expected_kind="customers")
        self.assertIn("already exists", str(caught.exception))
        self.assertEqual(len(party_book.list_parties(self.store)), before)
        self.assertNotIn("New Customer", [p["name"] for p in party_book.list_parties(self.store)])

    def test_duplicate_inside_the_file_refuses_whole_import(self):
        text = CSV_TEXT + "customer,NEW customer,3 Road,,,\n"
        before = len(party_book.list_parties(self.store))
        with self.assertRaises(TransferError) as caught:
            import_parties_csv(self.store, text, expected_kind="customers")
        self.assertIn("appears twice", str(caught.exception))
        self.assertEqual(len(party_book.list_parties(self.store)), before)

    def test_row_limit_refuses_the_file(self):
        with self.assertRaises(TransferError):
            parse_parties_csv(CSV_TEXT + CSV_TEXT.split("\n", 1)[1], limit=1)


if __name__ == "__main__":
    unittest.main()
