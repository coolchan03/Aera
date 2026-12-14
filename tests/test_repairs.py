"""Repairs and maintenance review prompt."""
from datetime import date
from fractions import Fraction
import unittest

from aera.repairs import repairs_check
from ledger_fixture import Book

START, END = date(2026, 1, 1), date(2026, 12, 31)


def book_with(*expenses):
    """expenses: (account_code, cents, posted_on, description)."""
    book = Book()
    book.post("2026-01-02", "Owner money", ("1010", 10_000_000), ("3300", -10_000_000))
    for code, cents, posted_on, description in expenses:
        book.post(posted_on, description, (code, cents), ("1010", -cents))
    return book


class RepairsCheckTests(unittest.TestCase):
    def test_below_threshold_gives_no_warning(self):
        result = repairs_check(book_with(("6100", 950_000, "2026-02-01", "Rent"),
                                         ("6300", 50_000, "2026-03-01", "Faucet")).view(), START, END)
        self.assertIsNone(result.warning)
        self.assertEqual(result.items, ())
        self.assertFalse(result.needs_review)
        data = result.as_dict()
        self.assertEqual((data["repairs_total"], data["expenses_total"], data["share_percent"]),
                         ("500.00", "10000.00", "5.00"))

    def test_at_or_above_threshold_warns_for_review_only(self):
        result = repairs_check(book_with(("6100", 900_000, "2026-02-01", "Rent"),
                                         ("6300", 100_000, "2026-03-01", "Roof patch")).view(), START, END)
        self.assertEqual(result.share, Fraction(1, 10))
        self.assertIsNotNone(result.warning)
        self.assertIn("may need to be capitalized and depreciated instead of expensed", result.warning)
        self.assertIn("10.00%", result.warning)
        self.assertNotIn("must", result.warning.lower())
        self.assertTrue(result.as_dict()["needs_review"])

    def test_large_items_are_listed(self):
        result = repairs_check(book_with(("6100", 10_000_000, "2026-02-01", "Rent"),
                                         ("6300", 250_000, "2026-05-01", "New HVAC unit"),
                                         ("6300", 249_999, "2026-06-01", "Gutter work")).view(),
                               START, END)
        self.assertIsNone(result.warning)  # about 4.8% of expenses
        self.assertEqual([i.description for i in result.items], ["New HVAC unit"])
        item = result.as_dict()["items"][0]
        self.assertEqual((item["amount"], item["posted_on"]), ("2500.00", "2026-05-01"))
        self.assertTrue(result.needs_review)
        self.assertTrue(any("may need to be" in m for m in result.messages))
        lowered = repairs_check(book_with(("6300", 100_000, "2026-05-01", "Pump")).view(), START, END,
                                item_threshold="1000.00")
        self.assertEqual(len(lowered.items), 1)

    def test_zero_expenses_gives_no_warning(self):
        result = repairs_check(book_with().view(), START, END)
        self.assertIsNone(result.share)
        self.assertIsNone(result.warning)
        self.assertEqual(result.as_dict()["share_percent"], None)
        self.assertEqual(result.as_dict()["expenses_total"], "0.00")

    def test_tax_depreciation_and_amortization_are_excluded(self):
        book = book_with(("6100", 900_000, "2026-02-01", "Rent"),
                         ("6300", 100_000, "2026-03-01", "Roof patch"),
                         ("6400", 5_000_000, "2026-12-31", "Depreciation"),
                         ("6410", 500_000, "2026-12-31", "Amortization"),
                         ("6900", 2_000_000, "2026-04-15", "Federal estimated tax"))
        result = repairs_check(book.view(), START, END)
        self.assertEqual(result.expenses_total, Fraction(10_000))
        self.assertIsNotNone(result.warning)
        self.assertEqual(set(result.excluded_account_ids),
                         {book.by_code["6400"], book.by_code["6410"], book.by_code["6900"]})

    def test_period_and_custom_share_threshold(self):
        book = book_with(("6100", 900_000, "2026-02-01", "Rent"),
                         ("6300", 100_000, "2025-12-15", "Last year's roof"))
        self.assertEqual(repairs_check(book.view(), START, END).repairs_total, 0)
        result = repairs_check(book_with(("6100", 900_000, "2026-02-01", "Rent"),
                                         ("6300", 100_000, "2026-03-01", "Roof")).view(),
                               START, END, share_threshold=Fraction(20, 100))
        self.assertIsNone(result.warning)

    def test_bad_arguments_are_refused(self):
        view = book_with().view()
        for options in ({"share_threshold": 0.1}, {"share_threshold": Fraction(0)},
                        {"share_threshold": Fraction(2)}, {"item_threshold": 2500.0},
                        {"item_threshold": "0"}, {"item_threshold": "1.005"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                repairs_check(view, START, END, **options)
        with self.assertRaises(ValueError):
            repairs_check(view, END, START)


if __name__ == "__main__":
    unittest.main()
