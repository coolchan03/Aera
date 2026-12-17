import unittest
from decimal import Decimal as D

from aera.reports import Split, annual_profit_and_loss, ReportError

TYPES = {"Checking": "ASSET", "Income": "INCOME", "Rent": "EXPENSE"}


def splits():
    out = []
    n = 0
    for year, income, rent in ((2022, "100.00", "30.00"), (2023, "150.00", "40.00"), (2024, "0", "0")):
        for account, amount in (("Income", "-" + income), ("Rent", rent)):
            n += 1
            if D(amount) != 0:
                out.append(Split(f"s{n}", f"t{n}", f"{year}-06-01", account, D(amount)))
                out.append(Split(f"s{n}b", f"t{n}", f"{year}-06-01", "Checking", -D(amount)))
    return out


class AnnualColumnsTests(unittest.TestCase):
    def test_each_year_is_its_own_column(self):
        cols = annual_profit_and_loss(splits(), TYPES, years=[2022, 2023], source_revision=9)
        self.assertEqual([c.year for c in cols.columns], [2022, 2023])
        self.assertEqual(cols.columns[0].report.income["Income"].amount, D("100.00"))
        self.assertEqual(cols.columns[1].report.income["Income"].amount, D("150.00"))

    def test_net_income_per_year(self):
        cols = annual_profit_and_loss(splits(), TYPES, [2022, 2023], 9)
        self.assertEqual([c.report.net_income for c in cols.columns], [D("70.00"), D("110.00")])

    def test_year_with_no_activity_is_a_zero_column_not_missing(self):
        cols = annual_profit_and_loss(splits(), TYPES, [2024, 2025], 9)
        self.assertEqual([c.report.net_income for c in cols.columns], [D("0"), D("0")])

    def test_rows_are_the_union_of_accounts_across_years(self):
        cols = annual_profit_and_loss(splits(), TYPES, [2022, 2023], 9)
        self.assertEqual(cols.income_rows, ("Income",))
        self.assertEqual(cols.expense_rows, ("Rent",))

    def test_duplicate_or_empty_years_are_rejected(self):
        for bad in ([], [2022, 2022]):
            with self.subTest(years=bad), self.assertRaises(ReportError):
                annual_profit_and_loss(splits(), TYPES, bad, 9)


if __name__ == "__main__":
    unittest.main()
