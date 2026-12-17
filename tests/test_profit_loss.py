import unittest
from decimal import Decimal as D

from aera.reports import Split, profit_and_loss, ReportError

TYPES = {"Checking": "ASSET", "Income": "INCOME", "Fees": "EXPENSE", "Rent": "EXPENSE"}


def splits():
    return [
        Split("s1", "t1", "2026-01-05", "Checking", D("500.00")),
        Split("s2", "t1", "2026-01-05", "Income", D("-500.00")),
        Split("s3", "t2", "2026-01-06", "Fees", D("3.10")),
        Split("s4", "t2", "2026-01-06", "Checking", D("-3.10")),
        Split("s5", "t3", "2026-02-01", "Rent", D("100.00")),
        Split("s6", "t3", "2026-02-01", "Checking", D("-100.00")),
    ]


class ProfitLossTests(unittest.TestCase):
    def test_net_income_is_income_minus_expenses_for_the_period(self):
        pl = profit_and_loss(splits(), TYPES, start="2026-01-01", end="2026-01-31", source_revision=3)
        self.assertEqual(pl.income["Income"].amount, D("500.00"))
        self.assertEqual(pl.expenses["Fees"].amount, D("3.10"))
        self.assertEqual(pl.net_income, D("496.90"))

    def test_activity_outside_the_period_is_excluded(self):
        pl = profit_and_loss(splits(), TYPES, "2026-01-01", "2026-01-31", 3)
        self.assertNotIn("Rent", pl.expenses)

    def test_figures_keep_source_split_ids(self):
        pl = profit_and_loss(splits(), TYPES, "2026-01-01", "2026-02-28", 3)
        self.assertEqual(pl.expenses["Rent"].split_ids, ("s5",))

    def test_balance_sheet_accounts_do_not_appear(self):
        pl = profit_and_loss(splits(), TYPES, "2026-01-01", "2026-02-28", 3)
        self.assertNotIn("Checking", list(pl.income) + list(pl.expenses))

    def test_unclassified_account_is_rejected_not_guessed(self):
        with self.assertRaises(ReportError):
            profit_and_loss(splits(), {"Checking": "ASSET"}, "2026-01-01", "2026-01-31", 3)

    def test_source_revision_and_period_are_recorded(self):
        pl = profit_and_loss(splits(), TYPES, "2026-01-01", "2026-01-31", 3)
        self.assertEqual((pl.source_revision, pl.start, pl.end), (3, "2026-01-01", "2026-01-31"))


if __name__ == "__main__":
    unittest.main()
