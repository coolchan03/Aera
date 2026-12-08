import unittest

from aera.counterparties import CounterpartyBook, CounterpartyError


class CounterpartyTests(unittest.TestCase):
    def test_vendor_w9_evidence_enables_1099_eligibility(self):
        book = CounterpartyBook()
        vendor = book.add("vendor-1", "Vendor", "vendor")
        self.assertFalse(vendor.w9_status == "available")
        book.record_w9("vendor-1", "w9-source-1", "2026-01-01")
        self.assertTrue(book.is_1099_eligible("vendor-1"))

    def test_customer_cannot_receive_vendor_w9(self):
        book = CounterpartyBook()
        book.add("customer-1", "Customer", "customer")
        with self.assertRaises(CounterpartyError):
            book.record_w9("customer-1", "w9-source-1", "2026-01-01")


if __name__ == "__main__":
    unittest.main()
