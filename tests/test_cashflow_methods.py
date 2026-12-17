import unittest
from decimal import Decimal as D

from aera.cashflow_indirect import CashFlowMethodError, indirect_cash_flow, reconcile_to_direct
from aera.reports import Split, cash_flow_statement

CASH = {"Cash"}
CATS = {"Revenue": "operating", "Expense": "operating", "Equipment": "investing", "Loan": "financing"}


def splits():
    rows = [
        ("T0", "2025-12-31", "Cash", "500.00"), ("T0", "2025-12-31", "Equity", "-500.00"),
        ("T1", "2026-02-10", "Cash", "170.00"), ("T1", "2026-02-10", "Revenue", "-170.00"),
        ("T2", "2026-03-05", "Cash", "-80.00"), ("T2", "2026-03-05", "Expense", "80.00"),
        ("T3", "2026-04-01", "Cash", "-50.00"), ("T3", "2026-04-01", "Equipment", "50.00"),
        ("T4", "2026-05-01", "Cash", "30.00"), ("T4", "2026-05-01", "Loan", "-30.00"),
    ]
    return [Split(f"s{i}", t, d, a, D(v)) for i, (t, d, a, v) in enumerate(rows, 1)]


class CashFlowMethodTests(unittest.TestCase):
    def test_direct_method_closing_cash(self):
        cf = cash_flow_statement(splits(), CASH, CATS, "2026-01-01", "2026-12-31", 1)
        self.assertEqual(cf.opening_cash, D("500.00"))
        self.assertEqual(cf.closing_cash, D("570.00"))

    def test_indirect_method_ties_to_direct_closing_cash(self):
        indirect = indirect_cash_flow(
            opening_cash=D("500.00"), net_income=D("100.00"),
            noncash_adjustments={"Depreciation": D("20.00")},
            working_capital={"Accounts receivable increase": D("-30.00")},
            investing=D("-50.00"), financing=D("30.00"))
        self.assertEqual(indirect["operating"], D("90.00"))
        self.assertEqual(indirect["closing"], D("570.00"))
        direct = cash_flow_statement(splits(), CASH, CATS, "2026-01-01", "2026-12-31", 1)
        result = reconcile_to_direct(indirect, direct.closing_cash)
        self.assertTrue(result["ties"])
        self.assertEqual(result["difference"], D("0.00"))

    def test_mismatch_between_methods_is_reported_not_forced(self):
        indirect = indirect_cash_flow(D("500.00"), D("100.00"), {}, {}, D("-50.00"), D("30.00"))
        result = reconcile_to_direct(indirect, D("571.00"))
        self.assertFalse(result["ties"])
        self.assertEqual(result["difference"], D("9.00"))

    def test_float_inputs_are_rejected(self):
        with self.assertRaises(CashFlowMethodError):
            indirect_cash_flow(500.0, D("100.00"), {}, {}, D("0"), D("0"))
