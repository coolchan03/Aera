import unittest
from decimal import Decimal as D

from aera.depreciation import dispose_asset, DepreciationError


class DisposalTests(unittest.TestCase):
    def test_gain_when_proceeds_exceed_net_book_value(self):
        d = dispose_asset(cost="1000.00", accumulated="600.00", proceeds="500.00", disposal_date="2026-06-30")
        self.assertEqual(d.net_book_value, D("400.00"))
        self.assertEqual(d.gain_loss, D("100.00"))
        self.assertEqual(d.kind, "gain")

    def test_loss_when_proceeds_are_below_net_book_value(self):
        d = dispose_asset("1000.00", "600.00", "300.00", "2026-06-30")
        self.assertEqual((d.gain_loss, d.kind), (D("-100.00"), "loss"))

    def test_break_even_is_neither_gain_nor_loss(self):
        self.assertEqual(dispose_asset("1000.00", "600.00", "400.00", "2026-06-30").kind, "none")

    def test_scrapped_asset_with_zero_proceeds_loses_net_book_value(self):
        self.assertEqual(dispose_asset("1000.00", "1000.00", "0", "2026-06-30").gain_loss, D("0.00"))
        self.assertEqual(dispose_asset("1000.00", "250.00", "0", "2026-06-30").gain_loss, D("-750.00"))

    def test_journal_lines_balance(self):
        d = dispose_asset("1000.00", "600.00", "500.00", "2026-06-30")
        self.assertEqual(sum((l.amount for l in d.lines), D("0")), D("0"))
        self.assertEqual({l.account for l in d.lines},
                         {"Cash", "Accumulated Depreciation", "Asset Cost", "Gain/Loss on Disposal"})

    def test_accumulated_above_cost_is_rejected(self):
        with self.assertRaises(DepreciationError):
            dispose_asset("100.00", "100.01", "0", "2026-06-30")

    def test_negative_proceeds_and_float_inputs_are_rejected(self):
        for args in (("100.00", "0", "-1", "2026-06-30"), (100.0, "0", "0", "2026-06-30")):
            with self.subTest(args=args), self.assertRaises(DepreciationError):
                dispose_asset(*args)


if __name__ == "__main__":
    unittest.main()
