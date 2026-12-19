import unittest
from decimal import Decimal as D

from aera import check_stock
from aera.check_stock import CheckStockError
from aera.checks import CheckError
from aera.check_flow import REQUIRED_LAYOUT_FIELDS


class CheckStockTests(unittest.TestCase):
    def test_at_least_four_valid_templates_with_required_fields(self):
        stocks = check_stock.list_stocks()
        self.assertGreaterEqual(len(stocks), 4)
        self.assertEqual(len({s["id"] for s in stocks}), len(stocks))
        for stock in stocks:
            layout = stock["layout"]
            names = {f.name for f in layout.fields}
            for name in REQUIRED_LAYOUT_FIELDS + ("amount_words", "check_number"):
                self.assertIn(name, names, stock["id"])
            for field in layout.fields:
                self.assertLessEqual(field.x + field.width, layout.page_width)
                self.assertLessEqual(field.y + field.height, layout.page_height)

    def test_unknown_stock_is_refused(self):
        with self.assertRaises(CheckError):
            check_stock.get_stock("no-such-stock")
        stock = check_stock.get_stock("laser3_top")
        self.assertEqual(stock["layout"].page_width, D("215.9"))

    def test_amount_words(self):
        self.assertEqual(check_stock.amount_words(D("123.50")), "One hundred twenty-three and 50/100")
        self.assertEqual(check_stock.amount_words(D("1000")), "One thousand and 00/100")
        self.assertEqual(check_stock.amount_words(D("0.05")), "Zero and 05/100")
        self.assertEqual(check_stock.amount_words(D("2500000.01")), "Two million five hundred thousand and 01/100")

    def test_bad_amounts_are_refused(self):
        for bad in (D("0"), D("-1.00"), D("1.005"), D("1000000000"), D("NaN"), True, "12.00"):
            with self.assertRaises(CheckStockError):
                check_stock.amount_words(bad)
