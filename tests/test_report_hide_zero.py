"""Hide zero rows: exact-zero account rows are removed; section totals, headers and net lines stay."""
import tempfile
import unittest
from decimal import Decimal as D

from aera.ui import services
from aera.ui.report_view import build_report

BANK, INCOME, ZERO_INCOME, ZERO_ASSET, EXPENSE = "bank", "income", "zero-income", "zero-asset", "expense"
TYPES = {BANK: "ASSET", INCOME: "INCOME", ZERO_INCOME: "INCOME", ZERO_ASSET: "ASSET", EXPENSE: "EXPENSE"}
POSTINGS = [
    {"command_id": "p1", "posted_on": "2026-03-01", "description": "Sale",
     "splits": [[BANK, "100.00"], [INCOME, "-100.00"]]},
    {"command_id": "p2", "posted_on": "2026-03-02", "description": "Cost",
     "splits": [[BANK, "-25.00"], [EXPENSE, "25.00"]]},
    {"command_id": "p3", "posted_on": "2026-03-03", "description": "In and out",
     "splits": [[BANK, "10.00"], [ZERO_INCOME, "-10.00"]]},
    {"command_id": "p4", "posted_on": "2026-03-04", "description": "Out and in",
     "splits": [[BANK, "-10.00"], [ZERO_INCOME, "10.00"]]},
    {"command_id": "p5", "posted_on": "2026-03-05", "description": "Zero asset in",
     "splits": [[BANK, "5.00"], [ZERO_ASSET, "-5.00"]]},
    {"command_id": "p6", "posted_on": "2026-03-06", "description": "Zero asset out",
     "splits": [[BANK, "-5.00"], [ZERO_ASSET, "5.00"]]},
]


def run(kind, hide_zero, **extra):
    return build_report(kind, POSTINGS, start="2026-01-01", end="2026-12-31", types=TYPES, names={},
                        demo=False, hide_zero=hide_zero, **extra)


class HideZeroTests(unittest.TestCase):
    def test_profit_and_loss_hides_zero_account_rows_only(self):
        shown = [list(r) for r in run("profit_and_loss", False).rows]
        hidden = [list(r) for r in run("profit_and_loss", True).rows]
        self.assertIn(["Income", ZERO_INCOME, "0.00"], shown)
        self.assertNotIn(["Income", ZERO_INCOME, "0.00"], hidden)
        self.assertIn(["Income", INCOME, "100.00"], hidden)
        self.assertIn(["Expense", EXPENSE, "25.00"], hidden)
        self.assertIn(["Net income", "", "75.00"], hidden)
        self.assertEqual(hidden[0], ["Section", "Account", "Amount"])

    def test_balance_sheet_hides_zero_detail_rows_and_keeps_totals(self):
        shown = [list(r) for r in run("balance_sheet", False).rows]
        hidden = [list(r) for r in run("balance_sheet", True).rows]
        self.assertIn(["Asset", ZERO_ASSET, "0.00"], shown)
        self.assertNotIn(["Asset", ZERO_ASSET, "0.00"], hidden)
        self.assertIn(["Asset", BANK, "75.00"], hidden)
        self.assertIn(["Current earnings", "", "75.00"], hidden)
        self.assertIn(["Total assets", "", "75.00"], hidden)
        self.assertIn(["Total liabilities and equity", "", "75.00"], hidden)

    def test_trial_balance_hides_zero_balances(self):
        shown = [list(r) for r in run("trial_balance", False).rows]
        hidden = [list(r) for r in run("trial_balance", True).rows]
        self.assertIn([ZERO_INCOME, "0.00"], shown)
        self.assertIn([ZERO_ASSET, "0.00"], shown)
        self.assertNotIn([ZERO_INCOME, "0.00"], hidden)
        self.assertNotIn([ZERO_ASSET, "0.00"], hidden)
        self.assertEqual(len(hidden), 4)  # header, bank, income, expense
        self.assertIn([BANK, "75.00"], hidden)

    def test_cash_flow_keeps_all_rows_because_they_are_section_totals(self):
        shown = run("cash_flow", False, cash_accounts=[BANK])
        hidden = run("cash_flow", True, cash_accounts=[BANK])
        self.assertEqual(hidden.rows, shown.rows)

    def test_drill_accounts_stay_aligned_with_filtered_rows(self):
        result = run("profit_and_loss", True)
        self.assertEqual(len(result.drill_accounts), len(result.rows))
        self.assertEqual(result.drill_accounts[1], INCOME)  # zero-income row is gone
        self.assertIsNone(result.drill_accounts[-1])


class ServicesHideZeroTests(unittest.TestCase):
    def test_run_report_accepts_the_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            demo = services.load_demo(folder)
            plain = services.run_report(demo, "profit_and_loss", "2026-01-01", "2026-12-31")
            hidden = services.run_report(demo, "profit_and_loss", "2026-01-01", "2026-12-31", hide_zero=True)
            self.assertEqual(hidden.rows, plain.rows)
            self.assertEqual(hidden.state, "ok")


if __name__ == "__main__":
    unittest.main()
