import unittest
from decimal import Decimal as D

from aera.reconciliation import Item, discrepancy_rows, find_discrepancies


class DiscrepancyRowsTests(unittest.TestCase):
    def test_changed_removed_and_late_items_become_report_rows(self):
        reconciled = [Item("t1", D("10.00")), Item("t2", D("5.00"))]
        current = [Item("t1", D("12.00")), Item("t3", D("7.00"))]
        rows = discrepancy_rows(find_discrepancies(reconciled, current))
        self.assertEqual(
            sorted((r["item_id"], r["kind"]) for r in rows),
            [("t1", "changed"), ("t2", "removed"), ("t3", "late")])
        self.assertTrue(all(set(r) == {"item_id", "kind", "label"} for r in rows))

    def test_no_discrepancies_gives_no_rows(self):
        same = [Item("t1", D("1.00"))]
        self.assertEqual(discrepancy_rows(find_discrepancies(same, same)), [])
