import json
import unittest
from decimal import Decimal as D

from aera.ar_ap import ReceivablesBook, BookError


def seeded():
    book = ReceivablesBook()
    book.create("AR", "INV-1", "cust-1", D("1000.00"), "2026-01-05")
    book.create("AR", "INV-2", "cust-1", D("200.00"), "2026-02-20")
    return book


class ArLifecycleTests(unittest.TestCase):
    def test_partial_payment_credit_and_refund_end_to_end(self):
        book = seeded()
        book.pay("INV-1", "PAY-1", D("300.00"))
        book.credit("INV-1", "CM-1", D("50.00"))
        book.refund("INV-1", "PAY-1", "REF-1", D("100.00"))
        self.assertEqual(book.balance("INV-1"), D("750.00"))
        self.assertEqual(book.status("INV-1"), "partial")

    def test_overpayment_is_rejected(self):
        with self.assertRaises(BookError):
            seeded().pay("INV-2", "PAY-9", D("999.00"))

    def test_deposit_with_merchant_fee_allocates_oldest_first(self):
        book = seeded()
        result = book.deposit("cust-1", gross=D("500.00"), merchant_fee=D("15.00"),
                              deposit_id="DEP-1")
        self.assertEqual(result["fee"], D("15.00"))
        self.assertEqual(result["unapplied"], D("0.00"))
        self.assertEqual(book.balance("INV-1"), D("500.00"))  # cleared by gross 500; fee is an expense
        self.assertEqual(book.balance("INV-2"), D("200.00"))

    def test_deposit_larger_than_open_balance_is_held_unapplied(self):
        book = seeded()
        result = book.deposit("cust-1", gross=D("1500.00"), merchant_fee=D("0.00"), deposit_id="DEP-2")
        self.assertEqual(result["unapplied"], D("300.00"))
        self.assertEqual(book.balance("INV-1"), D("0.00"))
        self.assertEqual(book.status("INV-1"), "paid")


class AgingAndSummaryTests(unittest.TestCase):
    def test_ar_summary_has_aging_buckets(self):
        book = seeded()
        summary = book.summary("AR", as_of="2026-03-31", buckets=(30, 60))
        cust = summary["cust-1"]
        self.assertEqual(cust["total"], D("1200.00"))
        self.assertEqual(cust["buckets"]["61+"], D("1000.00"))
        self.assertEqual(cust["buckets"]["31-60"], D("200.00"))

    def test_ap_side_is_separate_from_ar(self):
        book = seeded()
        book.create("AP", "BILL-1", "vend-1", D("400.00"), "2026-02-01")
        book.pay("BILL-1", "PAY-A", D("150.00"))
        self.assertEqual(book.summary("AP", as_of="2026-03-31", buckets=(30, 60))["vend-1"]["total"],
                         D("250.00"))
        self.assertNotIn("vend-1", book.summary("AR", as_of="2026-03-31", buckets=(30,)))


class PersistenceTests(unittest.TestCase):
    def test_book_round_trips_through_json_with_identical_summaries(self):
        book = seeded()
        book.pay("INV-1", "PAY-1", D("300.00"))
        book.refund("INV-1", "PAY-1", "REF-1", D("100.00"))
        text = json.dumps(book.to_dict(), sort_keys=True)
        restored = ReceivablesBook.from_dict(json.loads(text))
        self.assertEqual(restored.summary("AR", "2026-03-31", (30, 60)), book.summary("AR", "2026-03-31", (30, 60)))
        self.assertEqual(restored.balance("INV-1"), book.balance("INV-1"))
