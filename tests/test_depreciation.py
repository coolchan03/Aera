import unittest
from decimal import Decimal as D

from aera.depreciation import straight_line_schedule, DepreciationError


class StraightLineTests(unittest.TestCase):
    def test_annual_amounts_retire_depreciable_base_exactly(self):
        rows = straight_line_schedule(cost="1000.00", salvage="100.00", years=3)
        self.assertEqual([r.amount for r in rows], [D("300.00"), D("300.00"), D("300.00")])
        self.assertEqual(rows[-1].accumulated, D("900.00"))
        self.assertEqual(rows[-1].net_book_value, D("100.00"))

    def test_rounding_remainder_lands_in_final_year(self):
        rows = straight_line_schedule(cost="100.00", salvage="0", years=3)
        self.assertEqual([r.amount for r in rows], [D("33.33"), D("33.33"), D("33.34")])
        self.assertEqual(rows[-1].accumulated, D("100.00"))

    def test_disposal_year_stops_depreciation_after_it(self):
        rows = straight_line_schedule(cost="1000.00", salvage="0", years=5, disposed_in_year=2)
        self.assertEqual(len(rows), 2)

    def test_salvage_above_cost_is_rejected(self):
        with self.assertRaises(DepreciationError):
            straight_line_schedule(cost="100.00", salvage="200.00", years=3)

    def test_float_cost_is_rejected(self):
        with self.assertRaises(DepreciationError):
            straight_line_schedule(cost=100.0, salvage="0", years=3)


if __name__ == "__main__":
    unittest.main()
