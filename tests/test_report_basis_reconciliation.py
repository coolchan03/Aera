"""Report view basis, source revision, drills, filters and indirect cash flow tie-out."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.reports import Split
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.report_view import (build_report, cash_flow_reconciliation,
                                 cash_flow_reconciliation_rows, drilldown)


class BasisAndRevisionTests(unittest.TestCase):
    TYPES = {"bank": "ASSET", "income": "INCOME", "rent": "EXPENSE"}
    POSTINGS = [
        {"command_id": "c1", "posted_on": "2026-02-01", "description": "Receipt",
         "splits": [["bank", "100.00"], ["income", "-100.00", {"customer": "Acme"}]]},
        {"command_id": "c2", "posted_on": "2026-02-02", "description": "Rent",
         "splits": [["rent", "30.00", {"customer": "Acme"}], ["bank", "-30.00", {"customer": "Acme"}]]},
    ]

    def test_default_accrual_report_carries_real_source_revision(self):
        result = build_report("profit_and_loss", self.POSTINGS, start="2026-01-01", end="2026-12-31",
                              types=self.TYPES, names={}, demo=False, source_revision=12)
        self.assertEqual(result.source_revision, 12)
        self.assertEqual(result.basis, "accrual")
        rows = [list(r) for r in result.rows]
        self.assertIn(["Net income", "", "70.00"], rows)

    def test_filters_apply_to_accrual_report_and_drilldown(self):
        result = build_report("profit_and_loss", self.POSTINGS, start="2026-01-01", end="2026-12-31",
                              types=self.TYPES, names={}, demo=False,
                              filters={"customer": "Acme"})
        self.assertEqual([list(r) for r in result.rows][-1], ["Net income", "", "70.00"])
        result_other = build_report("profit_and_loss", self.POSTINGS, start="2026-01-01",
                                    end="2026-12-31", types=self.TYPES, names={}, demo=False,
                                    filters={"customer": "Beta"})
        self.assertEqual([list(r) for r in result_other.rows][-1], ["Net income", "", "0.00"])
        rows = drilldown(self.POSTINGS, "income", "2026-01-01", "2026-12-31",
                         filters={"customer": "Acme"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(drilldown(self.POSTINGS, "income", "2026-01-01", "2026-12-31",
                                   filters={"customer": "Beta"}), ())

    def test_general_ledger_rows_drill_to_the_account_but_totals_do_not(self):
        result = build_report("general_ledger", self.POSTINGS, start="2026-01-01", end="2026-12-31",
                              types=self.TYPES, names={}, demo=False, account="bank",
                              source_revision=4)
        self.assertEqual(result.drill_accounts[0], None)
        self.assertEqual(result.drill_accounts[1], None)
        self.assertEqual(result.drill_accounts[2], "bank")
        self.assertEqual(result.drill_accounts[-1], None)
        self.assertEqual(result.source_revision, 4)

    def test_cash_flow_targets_identify_contributing_accounts(self):
        result = build_report("cash_flow", self.POSTINGS, start="2026-01-01", end="2026-12-31",
                              types=self.TYPES, names={}, demo=False, cash_accounts=["bank"])
        operating_index = [list(r)[0] for r in result.rows].index("Operating")
        self.assertEqual(result.drill_accounts[operating_index], None)
        self.assertEqual(result.drill_targets[operating_index], ("income", "rent"))
        rows = drilldown(self.POSTINGS, result.drill_targets[operating_index],
                         "2026-01-01", "2026-12-31")
        self.assertEqual(len(rows), 2)

    def test_tax_basis_needs_explicit_adjustments_and_never_invents_rules(self):
        missing = build_report("profit_and_loss", self.POSTINGS, start="2026-01-01",
                               end="2026-12-31", types=self.TYPES, names={}, demo=False,
                               basis="tax")
        self.assertEqual(missing.state, "unavailable")
        self.assertIn("typed adjustments", missing.reason)
        result = build_report("profit_and_loss", self.POSTINGS, start="2026-01-01",
                              end="2026-12-31", types=self.TYPES, names={}, demo=False,
                              basis="tax", tax_adjustments=[
                                  {"label": "Meals limit (typed)", "amount": D("-5.00"),
                                   "source": "worksheet A"}])
        self.assertEqual(result.state, "ok")
        self.assertEqual(result.basis, "tax")
        rows = [list(r) for r in result.rows]
        self.assertIn(["Adjustment", "Meals limit (typed)", "-5.00", "worksheet A"], rows)
        self.assertIn(["Tax basis (DRAFT)", "Tax-adjusted income", "65.00",
                       "Management income plus typed adjustments"], rows)
        self.assertIn("tax basis, draft", result.title)

    def test_basis_is_refused_for_other_reports_and_unknown_basis_is_an_error(self):
        result = build_report("balance_sheet", self.POSTINGS, start="2026-01-01", end="2026-12-31",
                              types=self.TYPES, names={}, demo=False, basis="tax")
        self.assertEqual(result.state, "unavailable")
        with self.assertRaises(ValueError):
            build_report("profit_and_loss", self.POSTINGS, start="2026-01-01", end="2026-12-31",
                         types=self.TYPES, names={}, demo=False, basis="magic")


class CashFlowReconciliationTests(unittest.TestCase):
    TYPES = {"Cash": "BANK", "Equity": "EQUITY", "Income": "INCOME", "Rent": "EXPENSE",
             "Receivable": "RECEIVABLE", "Payable": "PAYABLE"}

    def test_indirect_ties_to_direct_with_working_capital(self):
        rows = [("t0", "2025-12-31", "Cash", "500"), ("t0", "2025-12-31", "Equity", "-500"),
                ("t1", "2026-02-01", "Receivable", "100"), ("t1", "2026-02-01", "Income", "-100"),
                ("t2", "2026-03-01", "Cash", "100"), ("t2", "2026-03-01", "Receivable", "-100"),
                ("t3", "2026-04-01", "Rent", "20"), ("t3", "2026-04-01", "Cash", "-20")]
        splits = [Split(f"s{i}", t, day, a, D(v)) for i, (t, day, a, v) in enumerate(rows, 1)]
        result = cash_flow_reconciliation(splits, self.TYPES, {"Cash"}, "2026-01-01", "2026-12-31", 2)
        self.assertEqual(result["reconciliation"]["difference"], D("0"))
        self.assertTrue(result["reconciliation"]["ties"])
        table = cash_flow_reconciliation_rows(result)
        self.assertIn(["Difference (indirect minus direct)", "0.00"], table)
        self.assertIn(["Ties", "yes"], table)

    def test_mismatch_is_shown_not_forced_to_zero(self):
        rows = [("t0", "2025-12-31", "Cash", "500"), ("t0", "2025-12-31", "Equity", "-500"),
                ("t1", "2026-02-01", "Cash", "100"), ("t1", "2026-02-01", "Income", "-100")]
        splits = [Split(f"s{i}", t, day, a, D(v)) for i, (t, day, a, v) in enumerate(rows, 1)]
        result = cash_flow_reconciliation(splits, self.TYPES, {"Cash"}, "2026-01-01", "2026-12-31", 2,
                                          noncash_adjustments={"Depreciation": D("-25.00")})
        self.assertEqual(result["reconciliation"]["difference"], D("-25.00"))
        self.assertFalse(result["reconciliation"]["ties"])
        table = cash_flow_reconciliation_rows(result)
        self.assertIn(["Difference (indirect minus direct)", "-25.00"], table)
        self.assertIn(["Ties", "no"], table)

    def test_service_passes_revision_and_reports_unavailable_without_company(self):
        self.assertIsNone(services.run_cash_flow_reconciliation(None, "2026-01-01", "2026-12-31"))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        workspace = services.load_demo(folder.name)
        result = services.run_cash_flow_reconciliation(workspace, "2026-01-01", "2026-12-31")
        self.assertEqual(result["reconciliation"]["difference"], D("0"))
        self.assertEqual(result["direct"].source_revision, CompanyStore(workspace.path).read().generation)


if __name__ == "__main__":
    unittest.main()
