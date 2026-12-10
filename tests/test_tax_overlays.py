import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from aera.native_reports import build_native_report
from aera.permissions import Role, UserPermissions
from aera.tax_overlays import SQLiteTaxOverlayStore, TaxOverlayBook
from aera.taxora import TaxoraContractError


class TaxOverlayTests(unittest.TestCase):
    def setUp(self):
        self.company_id = str(uuid4())
        self.sales_id, self.cash_id, self.expense_id, self.liability_id = (
            "a" * 32, "b" * 32, "c" * 32, "d" * 32)
        self.snapshot = SimpleNamespace(generation=3, payload_hash="e" * 64, metadata={
            "company_id": self.company_id, "currency": "USD"})
        self.native = SimpleNamespace(book=SimpleNamespace(fraction=100), details={
            "accounts": [
                {"id": self.sales_id, "type": "INCOME"},
                {"id": self.cash_id, "type": "BANK"},
                {"id": self.expense_id, "type": "EXPENSE"},
                {"id": self.liability_id, "type": "LIABILITY"},
            ],
            "transactions": [{
                "id": "source-sale", "posted_on": "2026-06-01", "currency": "USD",
                "splits": [
                    {"id": "sale-income", "account_id": self.sales_id,
                     "value": {"num": -10000, "denom": 100}},
                    {"id": "sale-cash", "account_id": self.cash_id,
                     "value": {"num": 10000, "denom": 100}},
                ],
            }],
        })
        self.reviewer = UserPermissions("tax-reviewer", Role.ACCOUNTANT, (self.company_id,))

    def proposal(self, *, generation=3, book_hash="e" * 64, scope="tax_only"):
        return {
            "proposal_id": str(uuid4()), "company_id": self.company_id,
            "source_package_id": str(uuid4()), "source_book_sha256": book_hash,
            "scope": scope, "tax_year": 2026, "reason": "Tax depreciation adjustment",
            "source_company_generation": generation,
            "journal": {
                "command_id": str(uuid4()), "company_id": self.company_id,
                "posted_on": "2026-06-30", "currency": "USD",
                "description": "Tax depreciation", "kind": "journal",
                "splits": [
                    {"account_id": self.expense_id, "value": "12.00", "memo": "tax expense"},
                    {"account_id": self.liability_id, "value": "-12.00", "memo": "tax basis"},
                ],
            },
        }

    def test_approved_tax_overlay_changes_only_tax_basis_report_and_survives_reopen(self):
        with TemporaryDirectory() as folder:
            store = SQLiteTaxOverlayStore(Path(folder) / "tax-overlays.sqlite")
            overlays = TaxOverlayBook(self.company_id, store=store, create=True)
            proposal = self.proposal()
            approval = overlays.approve(
                proposal, self.reviewer, current_generation=3, current_book_hash="e" * 64)
            self.assertEqual(approval["proposal"]["scope"], "tax_only")
            reopened = TaxOverlayBook(self.company_id, store=store)
            self.assertEqual(len(reopened.approvals), 1)
            self.assertEqual(len(reopened.approval_history), 1)
            self.assertEqual(reopened.approval_history[0]["actor_id"], "tax-reviewer")
            tax_report = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 12, 31), "tax", tax_overlay_book=reopened)
            book_report = build_native_report(
                self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                date(2026, 12, 31), "accrual")
            self.assertEqual(tax_report.income_summary, {
                self.sales_id: "-100.00", self.expense_id: "12.00"})
            self.assertEqual(tax_report.trial_balance, {
                self.cash_id: "100.00", self.sales_id: "-100.00",
                self.expense_id: "12.00", self.liability_id: "-12.00"})
            self.assertEqual(book_report.income_summary, {self.sales_id: "-100.00"})
            self.assertEqual(self.snapshot.generation, 3)
            self.assertEqual(len(self.native.details["transactions"]), 1)
            self.assertEqual(sum((Decimal(value) for value in tax_report.trial_balance.values()),
                                 Decimal("0")), Decimal("0"))

    def test_tax_overlay_approval_is_idempotent_and_stale_sources_reject(self):
        with TemporaryDirectory() as folder:
            overlays = TaxOverlayBook(
                self.company_id, store=SQLiteTaxOverlayStore(Path(folder) / "overlays.sqlite"),
                create=True)
            proposal = self.proposal()
            first = overlays.approve(proposal, self.reviewer, current_generation=3,
                                     current_book_hash="e" * 64)
            second = overlays.approve(proposal, self.reviewer, current_generation=3,
                                      current_book_hash="e" * 64)
            self.assertEqual(first, second)
            with self.assertRaisesRegex(TaxoraContractError, "stale"):
                overlays.approve(self.proposal(generation=2), self.reviewer,
                                 current_generation=3, current_book_hash="e" * 64)
            with self.assertRaisesRegex(TaxoraContractError, "company"):
                TaxOverlayBook(str(uuid4()), store=overlays.store, create=True).approve(
                    self.proposal(), self.reviewer, current_generation=3,
                    current_book_hash="e" * 64)
            changed = deepcopy(proposal)
            changed["reason"] = "Changed content under same proposal ID"
            with self.assertRaisesRegex(TaxoraContractError, "reused"):
                overlays.approve(changed, self.reviewer, current_generation=3,
                                 current_book_hash="e" * 64)

    def test_tax_report_rejects_missing_or_stale_overlay_book(self):
        with self.assertRaisesRegex(ValueError, "tax overlay"):
            build_native_report(self.snapshot, self.native, "income_summary", date(2026, 1, 1),
                                date(2026, 12, 31), "tax")
        with TemporaryDirectory() as folder:
            overlays = TaxOverlayBook(
                self.company_id, store=SQLiteTaxOverlayStore(Path(folder) / "overlays.sqlite"),
                create=True)
            overlays.approve(self.proposal(), self.reviewer, current_generation=3,
                             current_book_hash="e" * 64)
            stale_snapshot = SimpleNamespace(
                generation=4, payload_hash="f" * 64,
                metadata={"company_id": self.company_id, "currency": "USD"})
            with self.assertRaisesRegex(ValueError, "stale"):
                build_native_report(stale_snapshot, self.native, "income_summary",
                                    date(2026, 1, 1), date(2026, 12, 31), "tax",
                                    tax_overlay_book=overlays)

    def test_tax_overlay_rejects_financial_book_proposals_and_viewer(self):
        with TemporaryDirectory() as folder:
            overlays = TaxOverlayBook(
                self.company_id, store=SQLiteTaxOverlayStore(Path(folder) / "overlays.sqlite"),
                create=True)
            with self.assertRaisesRegex(TaxoraContractError, "tax-only"):
                overlays.approve(self.proposal(scope="financial_book"), self.reviewer,
                                 current_generation=3, current_book_hash="e" * 64)
            viewer = UserPermissions("viewer", Role.VIEWER, (self.company_id,))
            with self.assertRaises(PermissionError):
                overlays.approve(self.proposal(), viewer, current_generation=3,
                                 current_book_hash="e" * 64)


if __name__ == "__main__":
    unittest.main()
