import unittest
from decimal import Decimal as D

from aera.reports import Split, balance_sheet, ReportError

TYPES = {"Checking": "ASSET", "Loan": "LIABILITY", "Capital": "EQUITY", "Income": "INCOME", "Fees": "EXPENSE"}


def splits():
    return [
        Split("s1", "t1", "2026-01-01", "Checking", D("1000.00")),
        Split("s2", "t1", "2026-01-01", "Capital", D("-800.00")),
        Split("s3", "t1", "2026-01-01", "Loan", D("-200.00")),
        Split("s4", "t2", "2026-01-05", "Checking", D("500.00")),
        Split("s5", "t2", "2026-01-05", "Income", D("-500.00")),
        Split("s6", "t3", "2026-01-06", "Fees", D("3.10")),
        Split("s7", "t3", "2026-01-06", "Checking", D("-3.10")),
    ]


class BalanceSheetTests(unittest.TestCase):
    def test_assets_equal_liabilities_plus_equity_including_current_earnings(self):
        bs = balance_sheet(splits(), TYPES, as_of="2026-01-31", source_revision=4)
        self.assertEqual(bs.total_assets, D("1496.90"))
        self.assertEqual(bs.current_earnings, D("496.90"))
        self.assertEqual(bs.total_liabilities + bs.total_equity + bs.current_earnings, bs.total_assets)

    def test_liabilities_and_equity_are_shown_as_positive_figures(self):
        bs = balance_sheet(splits(), TYPES, "2026-01-31", 4)
        self.assertEqual(bs.liabilities["Loan"].amount, D("200.00"))
        self.assertEqual(bs.equity["Capital"].amount, D("800.00"))

    def test_figures_keep_source_split_ids(self):
        bs = balance_sheet(splits(), TYPES, "2026-01-31", 4)
        self.assertEqual(sorted(bs.assets["Checking"].split_ids), ["s1", "s4", "s7"])

    def test_activity_after_the_date_is_excluded(self):
        bs = balance_sheet(splits(), TYPES, "2026-01-01", 4)
        self.assertEqual(bs.total_assets, D("1000.00"))
        self.assertEqual(bs.current_earnings, D("0"))

    def test_unclassified_account_is_rejected(self):
        with self.assertRaises(ReportError):
            balance_sheet(splits(), {"Checking": "ASSET"}, "2026-01-31", 4)


if __name__ == "__main__":
    unittest.main()
