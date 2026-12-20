"""Year-end closing entry preview (advanced accounting)."""
import unittest
from decimal import Decimal as D

from aera.closing import ClosingError, closing_proposal, proposal_rows, proposal_to_dict

TYPES = {"inc1": "INCOME", "inc2": "INCOME", "exp1": "EXPENSE", "exp2": "EXPENSE",
         "bank": "ASSET", "re": "EQUITY"}
NAMES = {"inc1": "Service income", "inc2": "Interest income", "exp1": "Rent", "exp2": "Supplies",
         "bank": "Bank", "re": "Retained earnings"}


class ClosingTests(unittest.TestCase):
    def test_profit_closes_income_and_expense_to_retained_earnings(self):
        balances = {"inc1": D("-1000.00"), "exp1": D("400.00"), "bank": D("600.00")}
        proposal = closing_proposal(balances, TYPES, "re", "2026-12-31")
        self.assertEqual([(l.account, l.amount) for l in proposal.lines],
                         [("exp1", D("-400.00")), ("inc1", D("1000.00")), ("re", D("-600.00"))])
        self.assertEqual(sum(l.amount for l in proposal.lines), 0)
        self.assertEqual(proposal.income_total, D("1000.00"))
        self.assertEqual(proposal.expense_total, D("400.00"))
        self.assertEqual(proposal.net_income, D("600.00"))
        self.assertFalse(proposal.posts_to_ledger)
        self.assertEqual(proposal.entry_date, "2026-12-31")

    def test_loss_credits_retained_earnings_debit_balance(self):
        proposal = closing_proposal({"inc1": D("-200.00"), "exp1": D("500.00")}, TYPES, "re",
                                    "2026-12-31")
        self.assertEqual(proposal.net_income, D("-300.00"))
        self.assertIn(("re", D("300.00")), [(l.account, l.amount) for l in proposal.lines])
        self.assertEqual(sum(l.amount for l in proposal.lines), 0)

    def test_zero_balances_and_unclosed_types_are_untouched(self):
        proposal = closing_proposal({"inc1": D("-250.00"), "inc2": D("0.00"), "exp1": D("0.00"),
                                     "bank": D("250.00")}, TYPES, "re", "2026-12-31")
        self.assertEqual([l.account for l in proposal.lines], ["inc1", "re"])
        self.assertEqual(proposal.income_total, D("250.00"))
        self.assertEqual(proposal.expense_total, D("0.00"))

    def test_exact_rounding_of_fractional_balances(self):
        proposal = closing_proposal({"inc1": D("-10.005"), "exp1": D("0.004")}, TYPES, "re",
                                    "2026-12-31")
        self.assertEqual(sum(l.amount for l in proposal.lines), 0)

    def test_refusals(self):
        good = {"inc1": D("-100.00"), "exp1": D("40.00")}
        cases = [
            (good, TYPES, "re", "not-a-date", {}),
            (good, TYPES, "re", "2026-12-31", {"closed_through": "2026-12-31"}),
            (good, TYPES, "inc1", "2026-12-31", {}),  # not an equity account
            (good, TYPES, "missing", "2026-12-31", {}),
            (good, TYPES, "", "2026-12-31", {}),
            ({}, TYPES, "re", "2026-12-31", {}),
            ({"inc1": D("0.00")}, TYPES, "re", "2026-12-31", {}),
            ({"unknown": D("5.00")}, TYPES, "re", "2026-12-31", {}),
            ({"inc1": "5"}, TYPES, "re", "2026-12-31", {}),
            ({"inc1": D("NaN")}, TYPES, "re", "2026-12-31", {}),
            (good, TYPES, "re", "2026-12-31", {"description": "  "}),
        ]
        for balances, types, account, day, kwargs in cases:
            with self.subTest(account=account, day=day, kwargs=kwargs):
                with self.assertRaises(ClosingError):
                    closing_proposal(balances, types, account, day, **kwargs)

    def test_preview_rows_and_dict(self):
        proposal = closing_proposal({"inc1": D("-1000.00"), "exp1": D("400.00")}, TYPES, "re",
                                    "2026-12-31", description="Close 2026")
        rows = proposal_rows(proposal, NAMES)
        self.assertEqual(rows[0], ["Account", "Amount"])
        self.assertIn(["Service income", "1000.00"], rows)
        self.assertIn(["Rent", "-400.00"], rows)
        self.assertIn(["Retained earnings", "-600.00"], rows)
        self.assertEqual(rows[-3:], [["Income closed", "1000.00"], ["Expenses closed", "400.00"],
                                     ["Net income", "600.00"]])
        data = proposal_to_dict(proposal)
        self.assertEqual(data["net_income"], "600.00")
        self.assertEqual(data["description"], "Close 2026")


if __name__ == "__main__":
    unittest.main()
