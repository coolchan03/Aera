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

    def test_native_bank_cash_receivable_credit_and_payable_types_are_not_dropped(self):
        # Real companies save native account types (see aera.chart_records). Bank, cash and receivable
        # accounts are assets; credit card and payable accounts are liabilities. None may vanish.
        types = {"Bank": "BANK", "Cash": "CASH", "Debtors": "RECEIVABLE", "Card": "CREDIT",
                 "Vendors": "PAYABLE", "Capital": "EQUITY", "Sales": "INCOME"}
        data = [
            Split("a", "t1", "2026-01-01", "Bank", D("100.00")),
            Split("b", "t1", "2026-01-01", "Capital", D("-100.00")),
            Split("c", "t2", "2026-01-02", "Cash", D("20.00")),
            Split("d", "t2", "2026-01-02", "Sales", D("-20.00")),
            Split("e", "t3", "2026-01-03", "Debtors", D("30.00")),
            Split("f", "t3", "2026-01-03", "Sales", D("-30.00")),
            Split("g", "t4", "2026-01-04", "Bank", D("5.00")),
            Split("h", "t4", "2026-01-04", "Card", D("-5.00")),
            Split("i", "t5", "2026-01-05", "Sales", D("-7.00")),
            Split("j", "t5", "2026-01-05", "Vendors", D("7.00")),
        ]
        bs = balance_sheet(data, types, "2026-01-31", 4)
        self.assertEqual(bs.assets["Bank"].amount, D("105.00"))
        self.assertEqual(bs.assets["Cash"].amount, D("20.00"))
        self.assertEqual(bs.assets["Debtors"].amount, D("30.00"))
        self.assertEqual(bs.liabilities["Card"].amount, D("5.00"))
        self.assertEqual(bs.liabilities["Vendors"].amount, D("-7.00"))
        self.assertEqual(bs.total_assets, D("155.00"))
        self.assertEqual(bs.total_liabilities + bs.total_equity + bs.current_earnings, bs.total_assets)

    def test_unknown_native_type_is_rejected_not_dropped(self):
        with self.assertRaises(ReportError):
            balance_sheet([Split("a", "t1", "2026-01-01", "Shares", D("10.00"))],
                          {"Shares": "STOCK"}, "2026-01-31", 4)


if __name__ == "__main__":
    unittest.main()
