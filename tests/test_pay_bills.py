"""Pay bills helper: open vendor bills from saved records. Synthetic data only."""
import json
import tempfile
import unittest
from decimal import Decimal, Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import party_book
from aera.pay_bills import PayBillsError, bill_detail, bill_payments, open_bills
from aera.storage import CompanyStore

COMPANY = str(uuid4())


def make_company(folder):
    path = Path(folder) / "Synthetic.aera"
    CompanyStore.create(path, {"company_id": COMPANY, "name": "Synthetic", "currency": "USD",
                               "fraction": 100}, b"synthetic-payload")
    store = CompanyStore(path)
    customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic customer"})
    vendor = party_book.save_party(store, {"kind": "vendor", "name": "Synthetic vendor"})
    other = party_book.save_party(store, {"kind": "vendor", "name": "Another vendor"})
    return path, store, customer, vendor, other


class PayBillsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path, self.store, self.customer, self.vendor, self.other = make_company(self.folder.name)

    def _bill(self, vendor_id, amount, posted_on, terms=""):
        return party_book.create_document(self.store, "AP", vendor_id, amount, posted_on, terms=terms or None,
                                          lines=[("Synthetic line", amount)])

    def test_open_bills_filters_paid_and_sorted_by_due_date(self):
        first = self._bill(self.vendor["id"], "40.00", "2026-03-01", "Net 30")
        second = self._bill(self.other["id"], "25.00", "2026-03-02", "Net 10")
        invoice = party_book.create_document(self.store, "AR", self.customer["id"], "99.00", "2026-03-01",
                                             lines=[("Synthetic work", "99.00")])
        rows = open_bills(self.store)
        self.assertEqual([r["id"] for r in rows], [second, first])
        self.assertEqual(rows[0]["vendor_name"], "Another vendor")
        self.assertEqual(Decimal(rows[0]["balance"]), D("25.00"))
        self.assertEqual(Decimal(rows[1]["total"]), D("40.00"))
        self.assertNotIn(invoice, [r["id"] for r in rows])
        self.assertFalse(any(r["posted"] for r in rows))
        # pay the first bill in full: it leaves the open list
        party_book.record_payment(self.store, first, "40.00", "2026-03-05")
        rows = open_bills(self.store)
        self.assertEqual([r["id"] for r in rows], [second])
        # partial payment keeps the bill with the exact remaining balance
        party_book.record_payment(self.store, second, "10.00", "2026-03-06")
        rows = open_bills(self.store)
        self.assertEqual(Decimal(rows[0]["balance"]), D("15.00"))

    def test_bill_detail_and_payments(self):
        doc = self._bill(self.vendor["id"], "40.00", "2026-03-01", "Net 30")
        row = bill_detail(self.store, doc)
        self.assertEqual(row["id"], doc)
        self.assertEqual(bill_detail(self.store, row["number"])["id"], doc)
        self.assertEqual(bill_payments(self.store, doc), [])
        payment_id = party_book.record_payment(self.store, doc, "15.00", "2026-03-05")
        payments = bill_payments(self.store, doc)
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments[0]["payment_id"], payment_id)
        self.assertEqual(Decimal(payments[0]["amount"]), D("15.00"))
        self.assertFalse(payments[0]["posted"])
        with self.assertRaises(PayBillsError) as ctx:
            bill_detail(self.store, "BILL-9999")
        self.assertIn("No open bill with that number", str(ctx.exception))
        party_book.record_payment(self.store, doc, "25.00", "2026-03-06")
        with self.assertRaises(PayBillsError):
            bill_detail(self.store, doc)  # paid in full: no longer open

    def test_damaged_records_are_reported(self):
        self.store.save_records(json.dumps({"schema_version": 1, "receivables": "not-a-book"}))
        with self.assertRaises(PayBillsError):
            open_bills(self.store)

    def test_empty_store_has_no_open_bills(self):
        self.assertEqual(open_bills(self.store), [])


if __name__ == "__main__":
    unittest.main()
