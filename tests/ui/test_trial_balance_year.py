"""The trial balance closes earlier years' profit into one line, as the balance sheet does."""
import unittest
from decimal import Decimal

from aera.reports import Split
from aera.ui import report_view

TYPES = {"cash": "BANK", "sales": "INCOME", "rent": "EXPENSE"}


def entry(number, day, account, amount):
    return [Split(f"{number}a", str(number), day, account, Decimal(amount)),
            Split(f"{number}b", str(number), day, "cash", -Decimal(amount))]


class TrialBalanceYearTests(unittest.TestCase):
    def rows(self, end, fiscal=1):
        splits = entry(1, "2026-03-01", "sales", "-300.00") + entry(2, "2026-08-01", "rent", "50.00") \
            + entry(3, "2027-01-01", "sales", "-40.00")
        result = report_view._trial_balance(splits, end, {}, "t", TYPES, fiscal_start_month=fiscal)
        return {row[0]: (row[1], row[2]) for row in result.rows[1:]}

    def test_new_year_starts_income_and_expense_again(self):
        rows = self.rows("2027-12-31")
        self.assertEqual(rows["sales"], ("", "40.00"))
        self.assertNotIn("rent", rows)
        self.assertEqual(rows["Earnings from earlier years"], ("", "250.00"))
        self.assertEqual(rows["Total"], ("290.00", "290.00"))

    def test_same_year_and_fiscal_year_starting_in_july(self):
        self.assertNotIn("Earnings from earlier years", self.rows("2026-12-31"))
        rows = self.rows("2027-01-31", fiscal=7)
        self.assertEqual(rows["sales"], ("", "40.00"))
        self.assertEqual(rows["rent"], ("50.00", ""))
        self.assertEqual(rows["Earnings from earlier years"], ("", "300.00"))

    def test_percent_of_income_and_of_assets(self):
        splits = entry(1, "2026-03-01", "sales", "-200.00") + entry(2, "2026-04-01", "rent", "50.00")
        rows = report_view._with_percent(report_view._profit_and_loss(splits, TYPES, "2026-01-01", "2026-12-31",
                                                                       {}, "t")).rows
        self.assertEqual(rows[0][-1], "% of income")
        self.assertEqual({row[0] + row[1]: row[-1] for row in rows[1:]}["Net income"], "75.0")
        self.assertEqual({row[0] + row[1]: row[-1] for row in rows[1:]}["Expenserent"], "25.0")
        sheet = report_view._with_percent(report_view._balance_sheet(splits, TYPES, "2026-12-31", {}, "t"))
        self.assertEqual(sheet.rows[0][-1], "% of assets")
        self.assertEqual(sheet.rows[-1][-1], "100.0")


if __name__ == "__main__":
    unittest.main()
