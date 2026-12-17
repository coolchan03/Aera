"""Controlled P&L sign check: synthetic splits with the sign convention GnuCash uses natively
(debit positive, credit negative; income credit-normal). No native runtime is used here; the
real-book counterpart is tests/test_native_pl_signs.py."""
from decimal import Decimal
import unittest

from aera.reports import Split, profit_and_loss

TYPES = {"cash": "BANK", "income": "INCOME", "expense": "EXPENSE"}


class ReportSignConventionTests(unittest.TestCase):
    def splits(self):
        return [
            Split("s1", "t1", "2026-06-15", "cash", Decimal("125.25")),
            Split("s2", "t1", "2026-06-15", "income", Decimal("-125.25")),
            Split("s3", "t2", "2026-06-16", "expense", Decimal("40.00")),
            Split("s4", "t2", "2026-06-16", "cash", Decimal("-40.00")),
        ]

    def test_credit_income_is_negative_in_splits_and_positive_in_report(self):
        report = profit_and_loss(self.splits(), TYPES, "2026-01-01", "2026-12-31", 1)
        self.assertEqual(report.income["income"].amount, Decimal("125.25"))
        self.assertEqual(report.expenses["expense"].amount, Decimal("40.00"))
        self.assertEqual(report.net_income, Decimal("85.25"))

    def test_income_reversal_reduces_positive_income(self):
        splits = self.splits() + [Split("s5", "t3", "2026-06-20", "income", Decimal("25.25")),
                                  Split("s6", "t3", "2026-06-20", "cash", Decimal("-25.25"))]
        report = profit_and_loss(splits, TYPES, "2026-01-01", "2026-12-31", 1)
        self.assertEqual(report.income["income"].amount, Decimal("100.00"))

    def test_figure_keeps_source_split_ids_for_drilldown(self):
        report = profit_and_loss(self.splits(), TYPES, "2026-01-01", "2026-12-31", 1)
        self.assertEqual(report.income["income"].split_ids, ("s2",))
        self.assertEqual(report.expenses["expense"].split_ids, ("s3",))


if __name__ == "__main__":
    unittest.main()
