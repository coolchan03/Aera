"""Books Check: deterministic checks over saved splits, with not-available never shown as a pass."""
import unittest
from decimal import Decimal as D

from aera.ar_ap import ReceivablesBook
from aera.books_check import books_check
from aera.reports import Split

BANK, INCOME, EXPENSE, OTHER_INCOME = "bank", "income", "expense", "other-income"
TYPES = {BANK: "ASSET", INCOME: "INCOME", EXPENSE: "EXPENSE", OTHER_INCOME: "INCOME"}


def split(sid, account, amount, date="2026-03-01", tx=None):
    return Split(sid, tx or sid, date, account, D(amount))


def by_name(result):
    return {check.name: check for check in result.checks}


class BooksCheckTests(unittest.TestCase):
    def test_balanced_books_pass_and_details_show_the_figures(self):
        splits = [split("s1", BANK, "100.00", tx="t1"), split("s2", INCOME, "-100.00", tx="t1"),
                  split("s3", BANK, "-25.00", tx="t2"), split("s4", EXPENSE, "25.00", tx="t2")]
        result = books_check(splits, TYPES, "2026-03-31", 7, cash_accounts=[BANK])
        checks = by_name(result)
        self.assertTrue(checks["Trial balance balanced"].ok)
        self.assertIn("Debits 125.00 equal credits 125.00", checks["Trial balance balanced"].detail)
        self.assertTrue(checks["Known account types"].ok)
        self.assertTrue(checks["Balance sheet balances"].ok)
        self.assertIn("Assets 75.00 equal liabilities 0.00 plus equity 0.00 plus current earnings 75.00",
                      checks["Balance sheet balances"].detail)
        self.assertTrue(checks["Cash flow ties to cash accounts"].ok)
        self.assertTrue(checks["Unposted documents"].ok is None)  # no saved book supplied
        self.assertEqual(result.source_revision, 7)
        self.assertEqual(result.as_of, "2026-03-31")
        self.assertFalse(result.all_ok)  # a not-available check is never a pass
        self.assertEqual(result.failed, ())

    def test_unbalanced_splits_fail_trial_balance_and_balance_sheet(self):
        splits = [split("s1", BANK, "100.00", tx="t1"), split("s2", INCOME, "-90.00", tx="t1")]
        result = books_check(splits, TYPES, "2026-03-31", 1, cash_accounts=[BANK])
        checks = by_name(result)
        self.assertFalse(checks["Trial balance balanced"].ok)
        self.assertIn("differ from credits", checks["Trial balance balanced"].detail)
        self.assertFalse(checks["Balance sheet balances"].ok)
        self.assertFalse(checks["Cash flow ties to cash accounts"].ok)  # closing 90 vs cash 100
        self.assertEqual(result.all_ok, False)
        self.assertEqual(len(result.failed), 3)

    def test_unknown_account_type_fails_known_types_and_leaves_balance_sheet_not_available(self):
        splits = [split("s1", BANK, "100.00", tx="t1"), split("s2", "mystery", "-100.00", tx="t1")]
        result = books_check(splits, TYPES, "2026-03-31", 1, cash_accounts=[BANK])
        checks = by_name(result)
        self.assertFalse(checks["Known account types"].ok)
        self.assertIn("mystery", checks["Known account types"].detail)
        self.assertIsNone(checks["Balance sheet balances"].ok)
        self.assertIn("Not checked", checks["Balance sheet balances"].detail)
        self.assertIsNone(checks["Cash flow ties to cash accounts"].ok)
        self.assertIn("Not checked", checks["Cash flow ties to cash accounts"].detail)

    def test_unsupported_type_value_is_refused_by_the_balance_sheet_check(self):
        types = dict(TYPES, income="BOGUS")
        splits = [split("s1", BANK, "10.00", tx="t1"), split("s2", INCOME, "-10.00", tx="t1")]
        checks = by_name(books_check(splits, types, "2026-03-31", 1))
        self.assertFalse(checks["Known account types"].ok)
        self.assertIn("does not support", checks["Known account types"].detail)
        self.assertIsNone(checks["Balance sheet balances"].ok)

    def test_cash_check_not_available_without_cash_accounts(self):
        splits = [split("s1", BANK, "10.00", tx="t1"), split("s2", INCOME, "-10.00", tx="t1")]
        checks = by_name(books_check(splits, TYPES, "2026-03-31", 1))
        self.assertIsNone(checks["Cash flow ties to cash accounts"].ok)
        self.assertIn("No cash accounts", checks["Cash flow ties to cash accounts"].detail)
        checks = by_name(books_check(splits, TYPES, "2026-03-31", 1, cash_accounts=[]))
        self.assertIsNone(checks["Cash flow ties to cash accounts"].ok)

    def test_postings_after_as_of_are_ignored(self):
        splits = [split("s1", BANK, "10.00", date="2026-04-01", tx="t1")]
        checks = by_name(books_check(splits, TYPES, "2026-03-31", 1, cash_accounts=[BANK]))
        self.assertTrue(checks["Trial balance balanced"].ok)
        self.assertIn("No postings up to 2026-03-31", checks["Trial balance balanced"].detail)

    def test_no_postings_are_stated_not_counted_as_figures(self):
        result = books_check([], TYPES, "2026-03-31", 1, cash_accounts=[BANK])
        checks = by_name(result)
        self.assertTrue(checks["Trial balance balanced"].ok)
        self.assertIn("No postings up to 2026-03-31", checks["Trial balance balanced"].detail)
        self.assertTrue(checks["Known account types"].ok)
        self.assertTrue(checks["Balance sheet balances"].ok)
        self.assertIn("No postings", checks["Balance sheet balances"].detail)
        self.assertTrue(checks["Cash flow ties to cash accounts"].ok)
        self.assertIsNone(checks["Unposted documents"].ok)

    def test_unposted_documents_check(self):
        book = ReceivablesBook()
        book.create("AR", "INV-1", "customer-a", D("100.00"), "2026-03-01")
        book.create("AP", "BILL-1", "vendor-a", D("40.00"), "2026-03-02")
        checks = by_name(books_check([], TYPES, "2026-03-31", 1, receivables_book=book, links=[]))
        self.assertFalse(checks["Unposted documents"].ok)
        self.assertIn("INV-1", checks["Unposted documents"].detail)
        self.assertIn("BILL-1", checks["Unposted documents"].detail)
        self.assertIn("no control-account mapping", checks["Unposted documents"].detail)
        links = [{"doc_id": "INV-1", "native_transaction_id": "native-1"},
                 {"doc_id": "BILL-1", "native_transaction_id": "native-2"}]
        checks = by_name(books_check([], TYPES, "2026-03-31", 1, receivables_book=book, links=links))
        self.assertTrue(checks["Unposted documents"].ok)
        self.assertIn("All 2 saved document(s)", checks["Unposted documents"].detail)
        one = by_name(books_check([], TYPES, "2026-03-31", 1, receivables_book=book,
                                  links=[{"doc_id": "INV-1", "native_transaction_id": ""}]))
        self.assertFalse(one["Unposted documents"].ok)
        self.assertIn("2 of 2", one["Unposted documents"].detail)

    def test_empty_receivables_book_passes_unposted_documents(self):
        checks = by_name(books_check([], TYPES, "2026-03-31", 1, receivables_book=ReceivablesBook(), links=[]))
        self.assertTrue(checks["Unposted documents"].ok)
        self.assertEqual(checks["Unposted documents"].detail, "No saved invoices or bills.")


if __name__ == "__main__":
    unittest.main()
