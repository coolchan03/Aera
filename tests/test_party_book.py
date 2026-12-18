import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera.party_book import (LEDGER_NOTE, RecordError, create_document, list_documents, list_parties,
                             party_history, record_deposit, record_payment, save_party)
from aera.storage import CompanyStore


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    return CompanyStore(path)


CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "cust@example.test", "phone": "555-0100", "default_terms": "Net 30"}
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}


class PartyRecordTests(unittest.TestCase):
    def test_customer_and_vendor_saved_listed_and_edited(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = new_store(folder)
            cust = save_party(store, CUSTOMER)
            save_party(store, VENDOR)
            self.assertEqual(len(list_parties(store)), 2)
            edited = save_party(store, dict(CUSTOMER, name="Renamed Customer"), party_id=cust["id"])
            self.assertEqual(edited["name"], "Renamed Customer")
            self.assertEqual(edited["default_terms"], "Net 30")
            self.assertEqual({p["name"] for p in list_parties(store)}, {"Renamed Customer", "Synthetic Vendor"})

    def test_party_refusals_save_nothing(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = new_store(folder)
            cases = [
                (dict(CUSTOMER, name="   "), "name is required"),
                (dict(CUSTOMER, kind="employee"), "kind must be customer or vendor"),
                (dict(CUSTOMER, email="not-an-address"), "email does not look like an address"),
                (dict(CUSTOMER, phone="call me"), "phone may contain only"),
            ]
            for fields, expected in cases:
                with self.subTest(expected=expected):
                    with self.assertRaisesRegex(RecordError, expected):
                        save_party(store, fields)
            self.assertEqual(list_parties(store), [])

    def test_kind_cannot_change_on_edit(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = new_store(folder)
            cust = save_party(store, CUSTOMER)
            with self.assertRaisesRegex(RecordError, "cannot become a vendor"):
                save_party(store, dict(CUSTOMER, kind="vendor"), party_id=cust["id"])
            self.assertEqual(list_parties(store)[0]["kind"], "customer")


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        self.cust = save_party(self.store, CUSTOMER)["id"]
        self.vend = save_party(self.store, VENDOR)["id"]

    def test_invoice_and_bill_are_saved_and_labelled_not_posted(self):
        inv = create_document(self.store, "AR", self.cust, "1000.00", "2026-01-05")
        bill = create_document(self.store, "AP", self.vend, "400.00", "2026-02-01")
        self.assertEqual((inv, bill), ("INV-0001", "BILL-0001"))
        rows = list_documents(self.store)
        self.assertEqual({r["id"] for r in rows}, {"INV-0001", "BILL-0001"})
        self.assertTrue(all(r["ledger"] == LEDGER_NOTE for r in rows))
        self.assertEqual(next(r for r in rows if r["id"] == "INV-0001")["balance"], "1000.00")

    def test_payment_reduces_balance_through_the_book(self):
        inv = create_document(self.store, "AR", self.cust, "1000.00", "2026-01-05")
        record_payment(self.store, inv, "300.00", "2026-01-20")
        row = next(r for r in list_documents(self.store) if r["id"] == inv)
        self.assertEqual(row["balance"], "700.00")
        self.assertEqual(row["status"], "partial")

    def test_history_shows_documents_payments_and_open_balance(self):
        inv = create_document(self.store, "AR", self.cust, "1000.00", "2026-01-05")
        create_document(self.store, "AR", self.cust, "200.00", "2026-02-20")
        record_payment(self.store, inv, "300.00", "2026-01-20")
        history = party_history(self.store, self.cust)
        self.assertEqual(history["open_balance"], D("900.00"))
        self.assertEqual(len(history["documents"]), 2)
        self.assertEqual(history["payments"][0]["amount"], "300.00")
        self.assertEqual(history["payments"][0]["posted_on"], "2026-01-20")
        self.assertEqual(history["ledger"], LEDGER_NOTE)

    def test_party_with_no_open_items_has_zero_open_balance(self):
        history = party_history(self.store, self.vend)
        self.assertEqual(history["open_balance"], D("0"))
        self.assertEqual(history["documents"], [])

    def test_deposit_applies_oldest_first_and_reports_unapplied(self):
        create_document(self.store, "AR", self.cust, "1000.00", "2026-01-05")
        create_document(self.store, "AR", self.cust, "200.00", "2026-02-20")
        result = record_deposit(self.store, self.cust, "1500.00", "15.00", "2026-03-01")
        self.assertEqual(result["fee"], D("15.00"))
        self.assertEqual(result["unapplied"], D("300.00"))  # 1500 gross - 1200 applied; fee is an expense
        rows = {r["id"]: r for r in list_documents(self.store)}
        self.assertEqual(rows["INV-0001"]["balance"], "0.00")
        self.assertEqual(rows["INV-0002"]["balance"], "0.00")
        history = party_history(self.store, self.cust)
        self.assertEqual(history["deposits"][0]["posted_on"], "2026-03-01")
        self.assertEqual(history["open_balance"], D("0"))

    def test_state_survives_reopen(self):
        inv = create_document(self.store, "AR", self.cust, "1000.00", "2026-01-05")
        record_payment(self.store, inv, "250.00", "2026-01-09")
        reopened = CompanyStore(Path(self.folder.name) / "synthetic.aera")
        row = next(r for r in list_documents(reopened) if r["id"] == inv)
        self.assertEqual(row["balance"], "750.00")
        self.assertEqual(party_history(reopened, self.cust)["payments"][0]["posted_on"], "2026-01-09")


class RefusalTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        self.cust = save_party(self.store, CUSTOMER)["id"]
        self.vend = save_party(self.store, VENDOR)["id"]

    def assertRefused(self, expected, fn, *args):
        with self.assertRaisesRegex(RecordError, expected):
            fn(self.store, *args)
        self.assertEqual(list_documents(self.store), [])

    def test_document_without_party_is_refused(self):
        self.assertRefused("party is required", create_document, "AR", "", "100.00", "2026-01-05")
        self.assertRefused("party is required", create_document, "AR", None, "100.00", "2026-01-05")

    def test_document_with_unknown_party_is_refused(self):
        self.assertRefused("does not exist", create_document, "AR", "missing-id", "100.00", "2026-01-05")

    def test_invoice_to_vendor_and_bill_to_customer_are_refused(self):
        self.assertRefused("needs a customer", create_document, "AR", self.vend, "100.00", "2026-01-05")
        self.assertRefused("needs a vendor", create_document, "AP", self.cust, "100.00", "2026-01-05")

    def test_zero_and_negative_amounts_are_refused(self):
        self.assertRefused("must not be zero", create_document, "AR", self.cust, "0", "2026-01-05")
        self.assertRefused("must not be zero", create_document, "AR", self.cust, "0.00", "2026-01-05")
        self.assertRefused("must not be negative", create_document, "AR", self.cust, "-5.00", "2026-01-05")

    def test_non_numeric_amount_is_refused(self):
        self.assertRefused("must be a number", create_document, "AR", self.cust, "one hundred", "2026-01-05")

    def test_missing_or_bad_date_is_refused(self):
        self.assertRefused("date is missing", create_document, "AR", self.cust, "100.00", "")
        self.assertRefused("date is missing", create_document, "AR", self.cust, "100.00", None)
        self.assertRefused("YYYY-MM-DD", create_document, "AR", self.cust, "100.00", "05/01/2026")

    def test_payment_over_open_balance_is_refused(self):
        inv = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        with self.assertRaisesRegex(RecordError, "exceeds open balance"):
            record_payment(self.store, inv, "500.00", "2026-01-06")
        self.assertEqual(next(r for r in list_documents(self.store))["balance"], "100.00")

    def test_payment_refusals(self):
        inv = create_document(self.store, "AR", self.cust, "100.00", "2026-01-05")
        with self.assertRaisesRegex(RecordError, "must not be zero"):
            record_payment(self.store, inv, "0", "2026-01-06")
        with self.assertRaisesRegex(RecordError, "date is missing"):
            record_payment(self.store, inv, "10.00", "")
        with self.assertRaisesRegex(RecordError, "unknown document"):
            record_payment(self.store, "INV-9999", "10.00", "2026-01-06")

    def test_deposit_refusals(self):
        with self.assertRaisesRegex(RecordError, "needs a customer"):
            record_deposit(self.store, self.vend, "50.00", "0", "2026-01-06")
        with self.assertRaisesRegex(RecordError, "must not be zero"):
            record_deposit(self.store, self.cust, "0", "0", "2026-01-06")
        with self.assertRaisesRegex(RecordError, "cannot exceed"):
            record_deposit(self.store, self.cust, "10.00", "11.00", "2026-01-06")
        with self.assertRaisesRegex(RecordError, "date is missing"):
            record_deposit(self.store, self.cust, "10.00", "0", "")
        self.assertEqual(party_history(self.store, self.cust)["deposits"], [])


if __name__ == "__main__":
    unittest.main()
