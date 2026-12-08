import unittest
from datetime import date

from aera.reports import ReportError, ReportEngine, SourcePosting


class ReportTests(unittest.TestCase):
    def test_trial_balance_and_income_summary_preserve_basis_and_snapshot(self):
        rows = (
            SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "cash", "accrual"),
            SourcePosting("sales", "INCOME", "-100.00", date(2026, 1, 1), "sale", "accrual"),
        )
        report = ReportEngine().build(rows, basis="accrual", generation=4, book_hash="a" * 64)
        self.assertEqual(report.trial_balance["cash"], "100.00")
        self.assertEqual(report.income_summary["sales"], "-100.00")
        self.assertEqual(report.generation, 4)
        self.assertEqual(report.basis, "accrual")

    def test_mixed_basis_rows_are_rejected(self):
        rows = (SourcePosting("cash", "ASSET", "1", date(2026, 1, 1), "x", "cash"),)
        with self.assertRaises(ReportError):
            ReportEngine().build(rows, basis="accrual", generation=1, book_hash="a" * 64)


if __name__ == "__main__":
    unittest.main()
