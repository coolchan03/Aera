import unittest

from aera.counterparties import CounterpartyBook, CounterpartyError


class CounterpartyTests(unittest.TestCase):
    def test_vendor_w9_evidence_enables_1099_eligibility(self):
        book = CounterpartyBook()
        vendor = book.add("vendor-1", "Vendor", "vendor")
        self.assertFalse(vendor.w9_status == "available")
        book.record_w9("vendor-1", "w9-source-1", "2026-01-01")
        self.assertTrue(book.is_1099_eligible("vendor-1"))
        self.assertEqual(book.w9_history("vendor-1")[0].w9_source_id, "w9-source-1")

    def test_customer_cannot_receive_vendor_w9(self):
        book = CounterpartyBook()
        book.add("customer-1", "Customer", "customer")
        with self.assertRaises(CounterpartyError):
            book.record_w9("customer-1", "w9-source-1", "2026-01-01")

    def test_directory_lists_customers_and_vendors_deterministically(self):
        book = CounterpartyBook()
        book.add("vendor-2", "Zeta", "vendor")
        book.add("customer-1", "Alpha", "customer")
        book.add("vendor-1", "Beta", "vendor")
        self.assertEqual([row.counterparty_id for row in book.list()],
                         ["customer-1", "vendor-1", "vendor-2"])
        self.assertEqual([row.counterparty_id for row in book.list(kind="vendor")],
                         ["vendor-1", "vendor-2"])
        self.assertEqual([row.counterparty_id for row in book.list(kind=" vendor ")],
                         ["vendor-1", "vendor-2"])

    def test_counterparty_ids_are_normalized_for_w9_and_duplicates(self):
        book = CounterpartyBook()
        book.add(" vendor-1 ", "Vendor", " vendor ")
        book.record_w9(" vendor-1 ", "w9-source-1", "2026-01-01")
        self.assertTrue(book.is_1099_eligible("vendor-1"))
        with self.assertRaises(CounterpartyError):
            book.add("vendor-1", "Duplicate", "vendor")

    def test_w9_evidence_cannot_be_replaced_or_reused(self):
        book = CounterpartyBook()
        book.add("vendor-1", "Vendor One", "vendor")
        book.add("vendor-2", "Vendor Two", "vendor")
        book.record_w9("vendor-1", "w9-source-1", "2026-01-01")
        with self.assertRaises(CounterpartyError):
            book.record_w9("vendor-1", "w9-source-2", "2026-02-01")
        with self.assertRaises(CounterpartyError):
            book.record_w9("vendor-2", "w9-source-1", "2026-02-01")

    def test_w9_amendment_preserves_prior_evidence(self):
        book = CounterpartyBook()
        book.add("vendor-1", "Vendor One", "vendor")
        book.record_w9("vendor-1", "w9-source-1", "2026-01-01")
        amended = book.amend_w9(" vendor-1 ", "w9-source-2", "2027-01-01")
        self.assertEqual(amended.w9_source_id, "w9-source-2")
        self.assertEqual([item.w9_source_id for item in book.w9_history("vendor-1")],
                         ["w9-source-1", "w9-source-2"])
        with self.assertRaises(CounterpartyError):
            book.amend_w9("vendor-1", "w9-source-2", "2028-01-01")

    def test_w9_amendments_cannot_be_backdated(self):
        book = CounterpartyBook()
        book.add("vendor-1", "Vendor One", "vendor")
        book.record_w9("vendor-1", "w9-source-1", "2026-06-01")
        with self.assertRaises(CounterpartyError):
            book.amend_w9("vendor-1", "w9-source-2", "2026-05-31")

    def test_w9_batch_is_atomic(self):
        book = CounterpartyBook()
        book.add("vendor-1", "Vendor One", "vendor")
        book.add("vendor-2", "Vendor Two", "vendor")
        with self.assertRaises(CounterpartyError):
            book.record_w9_batch((
                {"counterparty_id": "vendor-1", "source_id": "w9-source-1", "received_on": "2026-01-01"},
                {"counterparty_id": "vendor-1", "source_id": "w9-source-2", "received_on": "2026-02-01"},
            ))
        self.assertFalse(book.is_1099_eligible("vendor-1"))
        self.assertEqual(book.w9_history("vendor-1"), ())

    def test_w9_batch_returns_recorded_evidence(self):
        book = CounterpartyBook()
        book.add("vendor-1", "Vendor One", "vendor")
        records = book.record_w9_batch((
            {"counterparty_id": "vendor-1", "source_id": "w9-source-1", "received_on": "2026-01-01"},))
        self.assertEqual(records[0].w9_source_id, "w9-source-1")


if __name__ == "__main__":
    unittest.main()
