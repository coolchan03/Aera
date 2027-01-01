"""Taxora export: Aera produces a payload Taxora's prepare_import accepts."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from aera import reports
from aera.assets import Asset
from aera.dashboard import postings_to_splits
from aera.taxora_export import build_export, write_export

D = Decimal


class TaxoraExportTests(unittest.TestCase):
    def _postings(self):
        return [
            {"command_id": "c1", "posted_on": "2026-02-10", "description": "Sale",
             "splits": [["bank", "300.00"], ["sales", "-300.00"]]},
            {"command_id": "c2", "posted_on": "2026-03-12", "description": "Expense",
             "splits": [["expenses", "80.00"], ["bank", "-80.00"]]},
        ]

    def _types(self):
        return {"bank": "ASSET", "sales": "INCOME", "expenses": "EXPENSE"}

    def test_builds_balanced_trial_balance(self):
        payload = build_export(
            company_id="11111111-2222-3333-4444-555555555555",
            tax_year=2026,
            accounting_basis="accrual",
            period_start="2026-01-01",
            period_end="2026-12-31",
            postings=self._postings(),
            account_types=self._types(),
            account_names={"bank": "Bank", "sales": "Sales", "expenses": "Expenses"},
            source_revision=7,
        )
        self.assertEqual(payload["schema_version"], "aera-taxora/1.0")
        self.assertEqual(payload["currency"], "USD")
        tb = payload["trial_balance"]
        debits = sum(D(r["debit"]) for r in tb)
        credits = sum(D(r["credit"]) for r in tb)
        self.assertEqual(debits, credits)
        # net debit balances tie to Aera trial balance
        aera_tb = reports.trial_balance(postings_to_splits(self._postings()), "2026-12-31", 7)
        self.assertEqual(len(tb), len(aera_tb.balances))
        # P&L and balance sheet present
        self.assertIsNotNone(payload["profit_and_loss"])
        self.assertEqual(payload["profit_and_loss"]["net_income"], "220.00")
        self.assertIsNotNone(payload["balance_sheet"])
        # source hash present
        self.assertEqual(len(payload["source"]["book_payload_sha256"]), 64)

    def test_asset_export_and_depreciation_schedule(self):
        asset = Asset(
            asset_id="A1", description="Equipment", acquisition_date="2026-07-01",
            placed_in_service="2026-07-15", cost=D("200.00"), depreciable=True,
            depreciable_reason="useful life over one year", business_use_pct=D("100"),
        )
        payload = build_export(
            company_id="11111111-2222-3333-4444-555555555555",
            tax_year=2026,
            accounting_basis="accrual",
            period_start="2026-01-01",
            period_end="2026-12-31",
            postings=self._postings(),
            account_types=self._types(),
            assets=[asset],
            source_revision=3,
        )
        self.assertEqual(len(payload["assets"]), 1)
        self.assertEqual(payload["assets"][0]["acquisition_date"], "2026-07-01")
        self.assertEqual(len(payload["depreciation_schedule"]), 1)
        self.assertEqual(payload["depreciation_schedule"][0]["asset_id"], "A1")

    def test_cash_basis_accepted(self):
        payload = build_export(
            company_id="c", tax_year=2026, accounting_basis="cash",
            period_start="2026-01-01", period_end="2026-12-31",
            postings=self._postings(), account_types=self._types(),
            basis_entries=[], source_revision=1,
        )
        self.assertEqual(payload["accounting_basis"], "cash")

    def test_rejects_non_usd(self):
        with self.assertRaises(ValueError):
            build_export(
                company_id="c", tax_year=2026, accounting_basis="accrual",
                period_start="2026-01-01", period_end="2026-12-31",
                postings=self._postings(), account_types=self._types(),
                currency="EUR", source_revision=1,
            )

    def test_prepare_import_accepts_payload(self):
        # Optional: only runs when AERA_TAXORA_PATH names a Taxora checkout.
        taxora_path = Path(os.environ.get("AERA_TAXORA_PATH") or "/nonexistent")
        if not (taxora_path / "taxora").is_dir():
            self.skipTest("Set AERA_TAXORA_PATH to a Taxora checkout")
        if str(taxora_path) not in sys.path:
            sys.path.insert(0, str(taxora_path))
        try:
            from taxora.integration import prepare_import
        except Exception as exc:
            self.skipTest(f"Taxora import failed: {exc}")

        payload = build_export(
            company_id="synthetic-company-001",
            tax_year=2024,
            accounting_basis="accrual",
            period_start="2024-01-01",
            period_end="2024-12-31",
            postings=[
                {"command_id": "c1", "posted_on": "2024-06-01", "description": "Interest",
                 "splits": [["cash", "1000.10"], ["interest", "-1000.10"]]},
            ],
            account_types={"cash": "ASSET", "interest": "INCOME"},
            account_names={"cash": "Cash", "interest": "Interest income"},
            source_revision="book-revision-7",
            export_id="export-001",
        )
        # write file and run prepare_import
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "export.json"
            write_export(str(path), payload)
            result = prepare_import(
                json.loads(path.read_text()),
                expected_company_id="synthetic-company-001",
                expected_tax_year=2024,
            )
        self.assertIn(result["status"], ("review_required", "duplicate"))
        self.assertFalse(result["posted"])


if __name__ == "__main__":
    unittest.main()
