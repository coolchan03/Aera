"""The general ledger for every account at once."""
import unittest
from decimal import Decimal as D

import test_sales_and_statements as base
from aera.ui import entry_service, services


class Tests(unittest.TestCase):
    setUp = base.Tests.setUp

    def test_each_account_opens_and_closes(self):
        bank = next(i for i, _n, t in self.accounts if t == "BANK")
        cost = next(i for i, _n, t in self.accounts if t == "EXPENSE")
        for day, amount in (("2025-12-30", "5.00"), ("2026-05-01", "7.00")):
            entry_service.post_command(self.ws, entry_service.new_register_command(
                self.ws, bank, cost, day, f"ink {amount}", None, D(amount)))
        result = services.run_report(self.ws, "general_ledger_all", "2026-01-01", "2026-12-31")
        self.assertEqual(result.state, "ok", result.reason)
        closing = [row[4] for row in result.rows if row[2] == "Closing balance"]
        self.assertEqual(sorted(closing), ["-12.00", "12.00"])
        self.assertEqual(sum(row[2] == "Opening balance" for row in result.rows), 2)
        self.assertIn(["", "2026-05-01", "ink 7.00"], [list(row[:3]) for row in result.rows])
        self.assertEqual(services.run_report(self.ws, "general_ledger_all", "2020-01-01", "2020-01-31").state,
                         "no data")


if __name__ == "__main__":
    unittest.main()
