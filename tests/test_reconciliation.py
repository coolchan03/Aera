import unittest
from decimal import Decimal as D

from aera.reconciliation import reconcile, find_discrepancies, ReconciliationError, Item


def items(*pairs):
    return [Item(item_id=i, amount=D(a)) for i, a in pairs]


class ReconcileTests(unittest.TestCase):
    def test_balances_tie_when_beginning_plus_cleared_equals_ending(self):
        result = reconcile(beginning="1000.00", ending="1122.15",
                           cleared=items(("a", "125.25"), ("b", "-3.10")))
        self.assertTrue(result.balanced)
        self.assertEqual(result.difference, D("0.00"))

    def test_difference_is_reported_not_forced_to_zero(self):
        result = reconcile(beginning="1000.00", ending="1200.00", cleared=items(("a", "125.25")))
        self.assertFalse(result.balanced)
        self.assertEqual(result.difference, D("74.75"))

    def test_float_balances_are_rejected(self):
        with self.assertRaises(ReconciliationError):
            reconcile(beginning=1000.0, ending="1.00", cleared=[])

    def test_discrepancies_flag_changed_removed_and_late_items(self):
        reconciled = items(("a", "10.00"), ("b", "20.00"), ("c", "30.00"))
        now = items(("a", "10.00"), ("b", "21.00"), ("d", "5.00"))
        kinds = {d.item_id: d.kind for d in find_discrepancies(reconciled, now)}
        self.assertEqual(kinds, {"b": "changed", "c": "removed", "d": "late"})

    def test_no_discrepancies_when_unchanged(self):
        same = items(("a", "10.00"))
        self.assertEqual(find_discrepancies(same, items(("a", "10.00"))), [])


if __name__ == "__main__":
    unittest.main()
