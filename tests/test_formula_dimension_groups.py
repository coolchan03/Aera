import unittest
from decimal import Decimal as D

from aera.formulas import FormulaError, dimension_rows, evaluate
from aera.reports import Split, profit_and_loss_by_dimension

TYPES = {"Checking": "ASSET", "Income": "INCOME", "Supplies": "EXPENSE"}


def sp(i, tx, account, amount, **dims):
    return Split(f"s{i}", tx, "2026-03-01", account, D(amount), dimensions=dims)


def grouped(dimension="customer"):
    splits = [
        sp(1, "t1", "Checking", "100.00"), sp(2, "t1", "Income", "-100.00", customer="Acme"),
        sp(3, "t2", "Checking", "50.00"), sp(4, "t2", "Income", "-50.00", customer="Beta"),
        sp(5, "t3", "Checking", "-25.00"), sp(6, "t3", "Supplies", "25.00"),
    ]
    return profit_and_loss_by_dimension(splits, TYPES, dimension, "2026-01-01", "2026-12-31", 1)


class DimensionGroupFormulaTests(unittest.TestCase):
    def test_formula_references_group_totals_by_name(self):
        rows = dimension_rows(grouped(), metric="net_income")
        self.assertEqual(evaluate("customer__Acme - customer__Beta", rows), D("50.00"))

    def test_unassigned_group_is_reachable_and_groups_sum_to_total(self):
        rows = dimension_rows(grouped(), metric="net_income")
        total = evaluate("customer__Acme + customer__Beta + customer___unassigned_", rows)
        self.assertEqual(total, D("125.00"))

    def test_unknown_group_name_is_rejected(self):
        rows = dimension_rows(grouped(), metric="net_income")
        with self.assertRaises(FormulaError):
            evaluate("customer__Gamma", rows)

    def test_values_that_map_to_the_same_name_are_rejected(self):
        splits = [sp(1, "t1", "Checking", "10.00"), sp(2, "t1", "Income", "-10.00", customer="A B"),
                  sp(3, "t2", "Checking", "5.00"), sp(4, "t2", "Income", "-5.00", customer="A-B")]
        g = profit_and_loss_by_dimension(splits, TYPES, "customer", "2026-01-01", "2026-12-31", 1)
        with self.assertRaises(FormulaError):
            dimension_rows(g, metric="net_income")

    def test_only_net_income_metric_is_supported(self):
        with self.assertRaises(FormulaError):
            dimension_rows(grouped(), metric="secret")
