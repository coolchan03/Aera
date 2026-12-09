import unittest
from datetime import date

from aera.reports import ReportError, ReportEngine, ReportSnapshot, SourcePosting, safe_ratio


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

    def test_cash_flow_summary_requires_explicit_cash_flow_classification(self):
        rows = (
            SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "cash", "accrual", "operating"),
            SourcePosting("equipment", "ASSET", "-25.00", date(2026, 1, 2), "buy", "accrual", "investing"),
        )
        report = ReportEngine().build(rows, basis="accrual", generation=1, book_hash="a" * 64)
        self.assertEqual(report.cash_flow_summary["operating"], "100.00")
        self.assertEqual(report.cash_flow_summary["investing"], "-25.00")

    def test_balance_sheet_summary_groups_explicit_balance_sheet_accounts(self):
        rows = (
            SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "cash", "cash"),
            SourcePosting("payable", "LIABILITY", "-40.00", date(2026, 1, 1), "bill", "cash"),
            SourcePosting("owner-equity", "EQUITY", "-60.00", date(2026, 1, 1), "capital", "cash"),
        )
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64)
        self.assertEqual(report.balance_sheet["ASSET"]["cash"], "100.00")
        self.assertEqual(report.balance_sheet["LIABILITY"]["payable"], "-40.00")

    def test_general_ledger_retains_source_detail_for_drill_through(self):
        rows = (SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "source-1", "cash"),)
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64)
        self.assertEqual(report.general_ledger[0]["source_id"], "source-1")
        self.assertEqual(report.general_ledger[0]["amount"], "100.00")

    def test_annual_columns_group_source_postings_by_year(self):
        rows = (
            SourcePosting("sales", "INCOME", "10.00", date(2025, 1, 1), "s1", "cash"),
            SourcePosting("sales", "INCOME", "12.00", date(2026, 1, 1), "s2", "cash"),
        )
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64)
        self.assertEqual(report.annual_columns["2025"]["sales"], "10.00")
        self.assertEqual(report.annual_columns["2026"]["sales"], "12.00")

    def test_monthly_and_quarterly_columns_are_deterministic(self):
        rows = (SourcePosting("sales", "INCOME", "10.00", date(2026, 2, 1), "s1", "cash"),
                SourcePosting("sales", "INCOME", "12.00", date(2026, 4, 1), "s2", "cash"))
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64)
        self.assertEqual(report.monthly_columns["2026-02"]["sales"], "10.00")
        self.assertEqual(report.quarterly_columns["2026-Q2"]["sales"], "12.00")

    def test_safe_ratio_uses_exact_values_and_rejects_zero_denominator(self):
        self.assertEqual(safe_ratio("10.00", "4.00"), "2.5")
        with self.assertRaises(ReportError):
            safe_ratio("10.00", "0.00")

    def test_custom_report_period_filters_source_postings_inclusively(self):
        rows = (SourcePosting("sales", "INCOME", "10.00", date(2026, 1, 1), "s1", "cash"),
                SourcePosting("sales", "INCOME", "12.00", date(2026, 2, 1), "s2", "cash"))
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64,
                                      period_start=date(2026, 2, 1), period_end=date(2026, 2, 1))
        self.assertEqual(report.trial_balance["sales"], "12.00")
        self.assertEqual(report.period_start, date(2026, 2, 1))
        self.assertEqual(report.period_end, date(2026, 2, 1))

    def test_dimensional_filters_select_source_postings(self):
        rows = (SourcePosting("cash", "ASSET", "10.00", date(2026, 1, 1), "sales-source",
                              "cash", dimensions={"department": "sales"}),
                SourcePosting("cash", "ASSET", "20.00", date(2026, 1, 1), "support-source",
                              "cash", dimensions={"department": "support"}))
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64,
                                      filters={" department ": "sales"})
        self.assertEqual(report.trial_balance["cash"], "10.00")
        self.assertEqual(tuple(row["source_id"] for row in report.general_ledger), ("sales-source",))

    def test_filter_dimensions_colliding_after_normalization_are_rejected(self):
        rows = (SourcePosting("cash", "ASSET", "10.00", date(2026, 1, 1), "source-1", "cash"),)
        with self.assertRaises(ReportError):
            ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64,
                                  filters={"department": "sales", " department ": "support"})

    def test_invalid_report_filters_fail_closed(self):
        with self.assertRaises(ReportError):
            ReportEngine().build((), basis="cash", generation=1, book_hash="a" * 64,
                                 filters={"department": 1})

    def test_grouping_dimensions_produce_grouped_snapshot_columns(self):
        rows = (SourcePosting("cash", "ASSET", "10.00", date(2026, 1, 1), "sales-source",
                              "cash", dimensions={"department": "sales"}),
                SourcePosting("cash", "ASSET", "20.00", date(2026, 1, 1), "support-source",
                              "cash", dimensions={"department": "support"}))
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64,
                                      group_by=("department",))
        self.assertEqual(report.grouped_columns[("sales",)]["cash"], "10.00")
        self.assertEqual(report.grouped_columns[("support",)]["cash"], "20.00")

    def test_grouped_columns_honor_custom_period_filter(self):
        rows = (SourcePosting("cash", "ASSET", "10.00", date(2026, 1, 1), "jan",
                              "cash", dimensions={"department": "sales"}),
                SourcePosting("cash", "ASSET", "20.00", date(2026, 2, 1), "feb",
                              "cash", dimensions={"department": "sales"}))
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64,
                                      period_start=date(2026, 2, 1), period_end=date(2026, 2, 1),
                                      group_by=("department",))
        self.assertEqual(report.grouped_columns[("sales",)]["cash"], "20.00")

    def test_snapshot_ratio_is_exact_and_rejects_zero_denominator(self):
        rows = (SourcePosting("sales", "INCOME", "100.00", date(2026, 1, 1), "sales",
                              "cash"),
                SourcePosting("cost", "EXPENSE", "25.00", date(2026, 1, 1), "cost",
                              "cash"))
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64)
        self.assertEqual(ReportEngine.ratio(report, "sales", "cost"), "4")
        with self.assertRaises(ReportError):
            ReportEngine.ratio(report, "sales", "missing")

    def test_snapshot_comparison_requires_shared_identity(self):
        engine = ReportEngine()
        baseline = engine.build((SourcePosting("cash", "ASSET", "10.00", date(2026, 1, 1),
                                                "base", "cash"),),
                                basis="cash", generation=1, book_hash="a" * 64)
        current = engine.build((SourcePosting("cash", "ASSET", "15.00", date(2026, 1, 1),
                                               "current", "cash"),),
                               basis="cash", generation=2, book_hash="b" * 64)
        self.assertEqual(ReportEngine.compare(current, baseline)["cash"]["change"], "5.00")
        other = engine.build((), basis="accrual", generation=2, book_hash="b" * 64)
        with self.assertRaises(ReportError):
            ReportEngine.compare(current, other)

    def test_snapshot_comparison_output_is_immutable(self):
        report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "10.00", date(2026, 1, 1), "current", "cash"),),
            basis="cash", generation=1, book_hash="a" * 64)
        baseline = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "5.00", date(2026, 1, 1), "baseline", "cash"),),
            basis="cash", generation=1, book_hash="b" * 64)
        comparison = ReportEngine.compare(report, baseline)
        with self.assertRaises(TypeError):
            comparison["cash"]["change"] = "tampered"

    def test_report_freshness_rejects_changed_generation_or_book(self):
        report = ReportEngine().build((), basis="cash", generation=3, book_hash="a" * 64)
        self.assertTrue(ReportEngine.validate_freshness(report, generation=3, book_hash="a" * 64))
        with self.assertRaises(ReportError):
            ReportEngine.validate_freshness(report, generation=4, book_hash="a" * 64)
        with self.assertRaises(ReportError):
            ReportEngine.validate_freshness(report, generation=3, book_hash="b" * 64)

    def test_mixed_basis_rows_are_rejected(self):
        rows = (SourcePosting("cash", "ASSET", "1", date(2026, 1, 1), "x", "cash"),)
        with self.assertRaises(ReportError):
            ReportEngine().build(rows, basis="accrual", generation=1, book_hash="a" * 64)

    def test_report_snapshot_values_are_immutable(self):
        rows = (SourcePosting("cash", "ASSET", "1.00", date(2026, 1, 1), "x", "cash"),)
        report = ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64)
        with self.assertRaises(TypeError):
            report.trial_balance["cash"] = "2.00"
        with self.assertRaises(TypeError):
            report.general_ledger[0]["amount"] = "2.00"

    def test_direct_report_snapshot_construction_is_also_immutable(self):
        report = ReportSnapshot("cash", 1, "a" * 64, {"cash": "1.00"}, {}, {}, {},
                                ({"source_id": "source-1"},), {}, {}, {})
        with self.assertRaises(TypeError):
            report.trial_balance["cash"] = "2.00"
        with self.assertRaises(TypeError):
            report.general_ledger[0]["source_id"] = "tampered"

    def test_direct_report_snapshot_rejects_invalid_identity(self):
        with self.assertRaises(ReportError):
            ReportSnapshot("unknown", 1, "not-a-hash", {}, {}, {}, {}, (), {}, {}, {})

    def test_source_posting_identifiers_are_normalized(self):
        posting = SourcePosting(" cash ", "ASSET", "1.00", date(2026, 1, 1), " source-1 ", "cash")
        self.assertEqual(posting.account_id, "cash")
        self.assertEqual(posting.source_id, "source-1")
        with self.assertRaises(ReportError):
            SourcePosting("cash", "UNKNOWN", "1.00", date(2026, 1, 1), "source-2", "cash")

    def test_source_posting_enums_are_canonicalized(self):
        posting = SourcePosting("cash", " asset ", "1.00", date(2026, 1, 1),
                                "source-1", " CASH ", " OPERATING ")
        self.assertEqual(posting.account_type, "ASSET")
        self.assertEqual(posting.basis, "cash")
        self.assertEqual(posting.cash_flow_class, "operating")

    def test_source_posting_amount_is_canonicalized(self):
        posting = SourcePosting("cash", "ASSET", " 1.500 ", date(2026, 1, 1),
                                "source-1", "cash")
        self.assertEqual(posting.amount, "1.500")

    def test_duplicate_source_postings_are_rejected(self):
        rows = (SourcePosting("cash", "ASSET", "1.00", date(2026, 1, 1), "source-1", "cash"),
                SourcePosting("cash", "ASSET", "2.00", date(2026, 1, 2), "source-1", "cash"))
        with self.assertRaises(ReportError):
            ReportEngine().build(rows, basis="cash", generation=1, book_hash="a" * 64)

    def test_source_posting_requires_valid_date_and_basis(self):
        with self.assertRaises(ReportError):
            SourcePosting("cash", "ASSET", "1.00", "2026-01-01", "source-1", "cash")
        with self.assertRaises(ReportError):
            SourcePosting("cash", "ASSET", "1.00", date(2026, 1, 1), "source-1", "unknown")


if __name__ == "__main__":
    unittest.main()
