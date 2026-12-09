import unittest
from types import MappingProxyType

from aera.funds import FundBook, FundError


class FundTests(unittest.TestCase):
    def test_donation_and_release_retain_fund_donor_and_source_lineage(self):
        book = FundBook()
        book.add_fund("restricted-1", "Scholarship", "restricted")
        donation = book.record_donation("donation-1", "restricted-1", "donor-1", "100.00", "gift-1")
        self.assertEqual(donation["remaining"], "100.00")
        release = book.release("donation-1", "25.00", "student aid", "expense-1")
        self.assertEqual(release["remaining"], "75.00")
        self.assertEqual(release["fund_id"], "restricted-1")
        self.assertEqual(book.donations[0]["source_id"], "gift-1")
        self.assertEqual(book.releases[0]["source_id"], "expense-1")
        self.assertEqual(book.donor_summary()["donor-1"]["source_ids"],
                         ("expense-1", "gift-1"))
        self.assertIsInstance(book.donor_summary(), MappingProxyType)

    def test_releases_cannot_exceed_donation_or_reuse_source(self):
        book = FundBook()
        book.add_fund("general", "General", "unrestricted")
        book.record_donation("donation-1", "general", "donor-1", "10.00", "gift-1")
        with self.assertRaises(FundError):
            book.release("donation-1", "11.00", "purpose", "expense-1")
        book.release("donation-1", "5.00", "purpose", "expense-1")
        with self.assertRaises(FundError):
            book.release("donation-1", "1.00", "purpose", "expense-1")

    def test_unknown_restriction_and_duplicate_ids_fail_closed(self):
        book = FundBook()
        with self.assertRaises(FundError):
            book.add_fund("fund-1", "Fund", "conditional")
        book.add_fund("fund-1", "Fund", " unrestricted ")
        with self.assertRaises(FundError):
            book.add_fund(" fund-1 ", "Duplicate", "unrestricted")

    def test_donation_and_release_sources_are_unique(self):
        book = FundBook()
        book.add_fund("fund-1", "Fund", "restricted")
        book.record_donation("donation-1", "fund-1", "donor-1", "10.00", "source-1")
        with self.assertRaises(FundError):
            book.record_donation("donation-2", "fund-1", "donor-1", "5.00", "source-1")
        with self.assertRaises(FundError):
            book.release("donation-1", "1.00", "purpose", "source-1")

    def test_fund_summary_preserves_restriction_and_balances(self):
        book = FundBook()
        book.add_fund("restricted-1", "Scholarship", "restricted")
        book.record_donation("donation-1", "restricted-1", "donor-1", "100.00", "gift-1")
        book.release("donation-1", "25.00", "student aid", "expense-1")
        self.assertEqual(book.fund_summary()["restricted-1"]["source_ids"],
                         ("expense-1", "gift-1"))
        with self.assertRaises(FundError):
            book.fund_summary("unknown")

    def test_release_reversal_restores_donation_balance_and_preserves_release(self):
        book = FundBook()
        book.add_fund("restricted-1", "Scholarship", "restricted")
        book.record_donation("donation-1", "restricted-1", "donor-1", "100.00", "gift-1")
        book.release("donation-1", "25.00", "student aid", "expense-1")
        reversal = book.reverse_release(" expense-1 ", "reversal-1")
        self.assertEqual(reversal["remaining"], "100.00")
        self.assertEqual(book.donations[0]["remaining"], "100.00")
        self.assertEqual(book.donor_summary()["donor-1"]["source_ids"],
                         ("expense-1", "gift-1", "reversal-1"))
        self.assertEqual(len(book.releases), 1)
        with self.assertRaises(FundError):
            book.reverse_release("expense-1", "reversal-2")

    def test_release_batch_is_atomic(self):
        book = FundBook()
        book.add_fund("restricted-1", "Scholarship", "restricted")
        book.record_donation("donation-1", "restricted-1", "donor-1", "10.00", "gift-1")
        with self.assertRaises(FundError):
            book.release_batch((
                {"donation_id": "donation-1", "amount": "5.00", "purpose": "aid", "source_id": "expense-1"},
                {"donation_id": "donation-1", "amount": "6.00", "purpose": "aid", "source_id": "expense-2"},
            ))
        self.assertEqual(book.donations[0]["remaining"], "10.00")
        self.assertEqual(book.releases, ())

    def test_release_batch_returns_recorded_releases(self):
        book = FundBook()
        book.add_fund("restricted-1", "Scholarship", "restricted")
        book.record_donation("donation-1", "restricted-1", "donor-1", "10.00", "gift-1")
        releases = book.release_batch((
            {"donation_id": "donation-1", "amount": "3.00", "purpose": "aid", "source_id": "expense-1"},
            {"donation_id": "donation-1", "amount": "2.00", "purpose": "aid", "source_id": "expense-2"},
        ))
        self.assertEqual(tuple(item["amount"] for item in releases), ("3.00", "2.00"))
        self.assertEqual(book.donations[0]["remaining"], "5.00")


if __name__ == "__main__":
    unittest.main()
