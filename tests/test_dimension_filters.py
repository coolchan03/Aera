import unittest
from decimal import Decimal as D

from aera.reports import (Split, balance_sheet, cash_flow_statement, general_ledger,
                          profit_and_loss, profit_and_loss_by_dimension, trial_balance)

TYPES = {"Checking": "ASSET", "Income": "INCOME", "Supplies": "EXPENSE", "Equity": "EQUITY"}
CATS = {"Income": "operating", "Supplies": "operating"}


def splits():
    rows = [
        ("t0", "2025-12-31", "Checking", "500.00", {}), ("t0", "2025-12-31", "Equity", "-500.00", {}),
        ("t1", "2026-02-01", "Checking", "100.00", {"customer": "Acme"}),
        ("t1", "2026-02-01", "Income", "-100.00", {"customer": "Acme"}),
        ("t2", "2026-02-02", "Checking", "50.00", {"customer": "Beta"}),
        ("t2", "2026-02-02", "Income", "-50.00", {"customer": "Beta"}),
        ("t3", "2026-02-03", "Checking", "-25.00", {}), ("t3", "2026-02-03", "Supplies", "25.00", {}),
    ]
    return [Split(f"s{i}", t, d, a, D(v), dimensions=dims) for i, (t, d, a, v, dims) in enumerate(rows, 1)]


class DimensionFilterTests(unittest.TestCase):
    def test_trial_balance_filtered_to_one_customer(self):
        tb = trial_balance(splits(), "2026-12-31", 1, filters={"customer": "Acme"})
        self.assertEqual(tb.balances["Checking"].amount, D("100.00"))
        self.assertNotIn("Supplies", tb.balances)

    def test_profit_and_loss_filtered(self):
        pnl = profit_and_loss(splits(), TYPES, "2026-01-01", "2026-12-31", 1,
                              filters={"customer": "Beta"})
        self.assertEqual(pnl.net_income, D("50.00"))

    def test_unassigned_filter_selects_splits_without_the_dimension(self):
        pnl = profit_and_loss(splits(), TYPES, "2026-01-01", "2026-12-31", 1,
                              filters={"customer": "(unassigned)"})
        self.assertEqual(pnl.net_income, D("-25.00"))

    def test_balance_sheet_filtered(self):
        bs = balance_sheet(splits(), TYPES, "2026-12-31", 1, filters={"customer": "Acme"})
        self.assertEqual(bs.total_assets, D("100.00"))
        self.assertEqual(bs.current_earnings, D("100.00"))

    def test_general_ledger_filtered(self):
        gl = general_ledger(splits(), "Checking", "2026-01-01", "2026-12-31", 1,
                            filters={"customer": "Acme"})
        self.assertEqual([line.split_id for line in gl.lines], ["s3"])
        self.assertEqual(gl.closing_balance, D("100.00"))

    def test_dimension_grouping_respects_filters(self):
        g = profit_and_loss_by_dimension(splits(), TYPES, "customer", "2026-01-01", "2026-12-31", 1,
                                         filters={"customer": "Acme"})
        self.assertEqual(set(g.groups), {"Acme"})

    def test_cash_flow_filtered(self):
        cf = cash_flow_statement(splits(), {"Checking"}, CATS, "2026-01-01", "2026-12-31", 1,
                                 filters={"customer": "Acme"})
        self.assertEqual(cf.operating.amount, D("100.00"))
        # A filter applies to opening balances too: the undimensioned opening cash is not Acme's.
        self.assertEqual(cf.opening_cash, D("0.00"))
        self.assertEqual(cf.closing_cash, D("100.00"))

    def test_unfiltered_profit_and_loss_is_unchanged(self):
        pnl = profit_and_loss(splits(), TYPES, "2026-01-01", "2026-12-31", 1)
        self.assertEqual(pnl.net_income, D("125.00"))
