import unittest
from decimal import Decimal as D

from aera.reports import Split, profit_and_loss_by_dimension, ReportError

TYPES = {"Checking": "ASSET", "Income": "INCOME", "Supplies": "EXPENSE"}


def sp(i, tx, account, amount, **dims):
    return Split(f"s{i}", tx, "2026-03-01", account, D(amount), dimensions=dims)


def splits():
    return [
        sp(1, "t1", "Checking", "100.00"), sp(2, "t1", "Income", "-100.00", customer="Acme", project="P1"),
        sp(3, "t2", "Checking", "50.00"), sp(4, "t2", "Income", "-50.00", customer="Beta"),
        sp(5, "t3", "Supplies", "20.00", project="P1"), sp(6, "t3", "Checking", "-20.00"),
        sp(7, "t4", "Supplies", "5.00"), sp(8, "t4", "Checking", "-5.00"),
    ]


class DimensionGroupingTests(unittest.TestCase):
    def test_income_is_grouped_by_customer(self):
        g = profit_and_loss_by_dimension(splits(), TYPES, "customer", "2026-01-01", "2026-12-31", 2)
        self.assertEqual(g.groups["Acme"].income["Income"].amount, D("100.00"))
        self.assertEqual(g.groups["Beta"].income["Income"].amount, D("50.00"))

    def test_splits_without_the_dimension_land_in_an_explicit_unassigned_group(self):
        g = profit_and_loss_by_dimension(splits(), TYPES, "customer", "2026-01-01", "2026-12-31", 2)
        self.assertEqual(g.groups["(unassigned)"].expenses["Supplies"].amount, D("25.00"))

    def test_groups_add_up_to_the_ungrouped_total(self):
        g = profit_and_loss_by_dimension(splits(), TYPES, "project", "2026-01-01", "2026-12-31", 2)
        self.assertEqual(sum((p.net_income for p in g.groups.values()), D("0")), D("125.00"))

    def test_project_dimension_groups_independently(self):
        g = profit_and_loss_by_dimension(splits(), TYPES, "project", "2026-01-01", "2026-12-31", 2)
        self.assertEqual(g.groups["P1"].net_income, D("80.00"))

    def test_blank_dimension_name_is_rejected(self):
        with self.assertRaises(ReportError):
            profit_and_loss_by_dimension(splits(), TYPES, "", "2026-01-01", "2026-12-31", 2)


if __name__ == "__main__":
    unittest.main()
