"""Drill-down from a report row to the saved posting splits behind its account."""
import unittest
from decimal import Decimal as D

from aera.ui.report_view import build_report, drilldown

BANK, INCOME, EXPENSE = "bank", "income", "expense"
TYPES = {BANK: "ASSET", INCOME: "INCOME", EXPENSE: "EXPENSE"}
POSTINGS = [
    {"command_id": "c1", "posted_on": "2026-02-01", "description": "Receipt A",
     "splits": [[BANK, "100.00"], [INCOME, "-100.00"]]},
    {"command_id": "c2", "posted_on": "2026-03-01", "description": "Split entry",
     "splits": [[BANK, "50.00"], [INCOME, "-30.00"], [INCOME, "-20.00"]]},
    {"command_id": "c3", "posted_on": "2026-04-01", "description": "Later",
     "splits": [[BANK, "5.00"], [INCOME, "-5.00"]]},
]
RANGE = ("2026-01-01", "2026-12-31")


class DrilldownTests(unittest.TestCase):
    def test_rows_use_ledger_sign_other_accounts_and_saved_order(self):
        rows = drilldown(POSTINGS, INCOME, "2026-02-01", "2026-03-31")
        self.assertEqual([(r.date, r.description, r.transaction_id) for r in rows],
                         [("2026-02-01", "Receipt A", "c1"), ("2026-03-01", "Split entry", "c2"),
                          ("2026-03-01", "Split entry", "c2")])
        self.assertEqual([r.amount for r in rows], [D("-100.00"), D("-30.00"), D("-20.00")])
        self.assertEqual(rows[0].other_accounts, ((BANK, D("100.00")),))
        # both splits of the same posting are listed, each showing the other accounts
        self.assertEqual(rows[1].other_accounts, ((BANK, D("50.00")), (INCOME, D("-20.00"))))
        self.assertEqual(sum((r.amount for r in rows), D("0")), D("-150.00"))

    def test_date_window_is_inclusive_and_excludes_other_dates(self):
        self.assertEqual(len(drilldown(POSTINGS, BANK, "2026-02-01", "2026-02-01")), 1)
        self.assertEqual(len(drilldown(POSTINGS, BANK, "2026-04-01", "2026-12-31")), 1)
        self.assertEqual(drilldown(POSTINGS, BANK, "2026-05-01", "2026-12-31"), ())

    def test_account_with_no_splits_returns_empty_and_bad_input_is_refused(self):
        self.assertEqual(drilldown(POSTINGS, EXPENSE, *RANGE), ())
        with self.assertRaises(ValueError):
            drilldown(POSTINGS, "", *RANGE)
        with self.assertRaises(ValueError):
            drilldown(POSTINGS, INCOME, "2026-12-31", "2026-01-01")

    def test_report_results_map_detail_rows_to_accounts_and_totals_to_none(self):
        pnl = build_report("profit_and_loss", POSTINGS, start="2026-01-01", end="2026-12-31",
                           types=TYPES, names={}, demo=False)
        self.assertEqual(pnl.drill_accounts[0], None)
        self.assertEqual(pnl.drill_accounts[1], INCOME)  # the single income account row
        self.assertEqual(pnl.rows[2][0], "Net income")
        self.assertIsNone(pnl.drill_accounts[2])
        bs = build_report("balance_sheet", POSTINGS, start="2026-01-01", end="2026-12-31",
                          types=TYPES, names={}, demo=False)
        accounts = [a for a in bs.drill_accounts if a]
        self.assertEqual(sorted(set(accounts)), [BANK])  # earnings are one combined line, no account row
        self.assertIsNone(bs.drill_accounts[-1])  # total row
        tb = build_report("trial_balance", POSTINGS, start="2026-01-01", end="2026-12-31",
                          types=TYPES, names={}, demo=False)
        self.assertEqual(sorted(a for a in tb.drill_accounts if a), [BANK, INCOME])
        cf = build_report("cash_flow", POSTINGS, start="2026-01-01", end="2026-12-31",
                          types=TYPES, names={}, demo=False, cash_accounts=[BANK])
        self.assertTrue(all(a is None for a in cf.drill_accounts))
        check = build_report("books_check", POSTINGS, start="2026-01-01", end="2026-12-31",
                             types=TYPES, names={}, demo=False, cash_accounts=[BANK])
        self.assertTrue(all(a is None for a in check.drill_accounts))
        self.assertEqual(len(check.drill_accounts), len(check.rows))


if __name__ == "__main__":
    unittest.main()
