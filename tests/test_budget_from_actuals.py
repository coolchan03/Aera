"""A budget drafted from a year's posted actuals."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.budgets import BudgetError
from aera.ui import entry_service, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_draft_from_actuals_saves_and_compares(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        cost = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        sales = next(i for i, _n, t in self.accounts if t == "INCOME")
        for account, other, day, out, got in ((bank, cost, "2025-03-05", "200.00", ""),
                                              (bank, sales, "2025-04-05", "", "1000.00")):
            entry_service.post_command(self.ws, entry_service.new_register_command(
                self.ws, account, other, day, "x", D(got) if got else None, D(out) if out else None))
        rows = services.budget_rows_from_actuals(self.ws, "2025", "10%")
        self.assertEqual(sorted((period, amount) for _a, period, amount in rows),
                         [("2026-03", "220.00"), ("2026-04", "1100.00")])
        saved = services.save_budget_rows(self.ws, "Plan", rows)
        self.assertEqual(sorted(saved.lines.values()), [D("220.00"), D("1100.00")])
        for year, percent in (("2024", "0"), ("x", "0"), ("2025", "-101")):
            with self.assertRaises(BudgetError):
                services.budget_rows_from_actuals(self.ws, year, percent)

    def test_stray_spaces_do_not_hide_a_repeated_line(self):
        with self.assertRaisesRegex(BudgetError, "listed twice"):
            services.save_budget_rows(self.ws, "Plan", [("Rent", "2026-01", "1"), (" Rent ", "2026-01", "2")])


if __name__ == "__main__":
    unittest.main()
