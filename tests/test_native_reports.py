import unittest
from datetime import date
from types import SimpleNamespace

from aera.native_reports import build_native_report


class NativeReportTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = SimpleNamespace(generation=4, payload_hash="a" * 64)
        self.native = SimpleNamespace(book=SimpleNamespace(fraction=100), details={
            "accounts": [
                {"id": "root", "type": "ROOT"},
                {"id": "sales", "type": "INCOME"},
                {"id": "supplies", "type": "EXPENSE"},
                {"id": "cash", "type": "BANK"},
            ],
            "transactions": [
                {"id": "txn-1", "posted_on": "2026-01-02", "splits": [
                    {"id": "split-1", "account_id": "sales", "value": {"num": -10000, "denom": 100}},
                    {"id": "split-2", "account_id": "cash", "value": {"num": 10000, "denom": 100}},
                ]},
                {"id": "txn-2", "posted_on": "2026-01-03", "splits": [
                    {"id": "split-3", "account_id": "supplies", "value": {"num": 2500, "denom": 100}},
                    {"id": "split-4", "account_id": "cash", "value": {"num": -2500, "denom": 100}},
                ]},
            ]})

    def test_builds_fresh_accrual_report_from_native_transactions(self):
        report = build_native_report(
            self.snapshot, self.native, "income_summary", date(2026, 1, 1),
            date(2026, 1, 31), "accrual")
        self.assertEqual(report.income_summary, {"sales": "-100.00", "supplies": "25.00"})
        self.assertEqual(report.trial_balance, {
            "cash": "75.00", "sales": "-100.00", "supplies": "25.00"})
        self.assertEqual(report.generation, 4)
        self.assertEqual(report.book_hash, "a" * 64)
        self.assertEqual({row["source_id"] for row in report.general_ledger},
                         {"txn-1:split-1", "txn-1:split-2", "txn-2:split-3", "txn-2:split-4"})

    def test_rejects_cash_basis_without_cash_settlement_lineage(self):
        with self.assertRaises(ValueError):
            build_native_report(self.snapshot, self.native, "income_summary",
                                date(2026, 1, 1), date(2026, 1, 31), "cash")

    def test_rejects_native_amount_that_exceeds_currency_precision(self):
        self.native.details["transactions"][0]["splits"][0]["value"] = {"num": 1, "denom": 3}
        with self.assertRaises(ValueError):
            build_native_report(self.snapshot, self.native, "trial_balance",
                                date(2026, 1, 1), date(2026, 1, 31), "accrual")

    def test_rejects_postings_to_structural_root_account(self):
        self.native.details["transactions"][0]["splits"][0]["account_id"] = "root"
        with self.assertRaises(ValueError):
            build_native_report(self.snapshot, self.native, "trial_balance",
                                date(2026, 1, 1), date(2026, 1, 31), "accrual")


if __name__ == "__main__":
    unittest.main()
