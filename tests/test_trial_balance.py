import unittest
from decimal import Decimal as D

from aera.reports import Split, trial_balance, ReportError


def splits():
    return [
        Split("s1", "t1", "2026-01-05", "Checking", D("125.25")),
        Split("s2", "t1", "2026-01-05", "Income", D("-125.25")),
        Split("s3", "t2", "2026-01-06", "Fees", D("3.10")),
        Split("s4", "t2", "2026-01-06", "Checking", D("-3.10")),
    ]


class TrialBalanceTests(unittest.TestCase):
    def test_balances_by_account_and_totals_to_zero(self):
        tb = trial_balance(splits(), as_of="2026-01-31", source_revision=7)
        self.assertEqual(tb.balances["Checking"].amount, D("122.15"))
        self.assertEqual(tb.balances["Income"].amount, D("-125.25"))
        self.assertEqual(tb.balances["Fees"].amount, D("3.10"))
        self.assertEqual(sum((b.amount for b in tb.balances.values()), D("0")), D("0"))

    def test_each_figure_keeps_its_source_split_ids(self):
        tb = trial_balance(splits(), "2026-01-31", 7)
        self.assertEqual(sorted(tb.balances["Checking"].split_ids), ["s1", "s4"])

    def test_report_records_source_revision_and_date(self):
        tb = trial_balance(splits(), "2026-01-31", 7)
        self.assertEqual((tb.source_revision, tb.as_of), (7, "2026-01-31"))

    def test_splits_after_as_of_date_are_excluded(self):
        tb = trial_balance(splits(), as_of="2026-01-05", source_revision=7)
        self.assertNotIn("Fees", tb.balances)

    def test_unbalanced_transaction_is_rejected(self):
        bad = [Split("s1", "t1", "2026-01-05", "Checking", D("10.00")),
               Split("s2", "t1", "2026-01-05", "Income", D("-9.99"))]
        with self.assertRaises(ReportError):
            trial_balance(bad, "2026-01-31", 1)

    def test_float_amounts_are_rejected(self):
        with self.assertRaises(ReportError):
            trial_balance([Split("s1", "t1", "2026-01-05", "A", 1.0)], "2026-01-31", 1)


if __name__ == "__main__":
    unittest.main()
