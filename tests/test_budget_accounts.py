"""Budgets are typed with account names and compared only with that year's income, expense and budgeted accounts."""
import unittest
from decimal import Decimal as D

from aera.ui import services
from tests import test_itemized_inventory as base


class Tests(base.ItemizedInventoryBase):
    def test_names_match_actuals_and_other_accounts_stay_out(self):
        services.save_budget_rows(self.ws, "Typo", [("Ofice", "2026-01", "1")])
        self.assertIn("Ofice (not an account)", {r.account for r in services.budget_variance(self.ws, "Typo")[1]})
        services.save_budget_rows(self.ws, "B", [("office and administration", "2026-01", "5")])
        doc = base.docs.approve_document(self.store, self.bill_fields(posted_on="2026-03-05"))
        services.post_document(self.ws, doc)
        _budget, rows = services.budget_variance(self.ws, "B")
        found = {(r.account, r.period): r.actual for r in rows}
        self.assertEqual(found[("Office and administration", "2026-03")], D("9.29"))
        self.assertNotIn("Accounts payable", {account for account, _period in found})
        services.save_budget_rows(self.ws, "N", [("Office and administration", "2025-01", "5")])
        self.assertEqual([r.period for r in services.budget_variance(self.ws, "N")[1]], ["2025-01"])


if __name__ == "__main__":
    unittest.main()
