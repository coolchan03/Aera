"""An order with lines is converted by quantity; a typed amount must not be silently ignored."""
import unittest

from aera.ui.worksheet_logic import OrdersSheet


class Tests(unittest.TestCase):
    def data(self, done="", asked=""):
        return {"orders": [["E-1", "estimate", "Lee", "100.00", "draft", done, asked]],
                "lines": [["E-1", "", "Work", "Sales", "4", "25.00", "", "1"]]}

    def test_amount_and_earlier_amount_conversions_are_refused(self):
        sheet = OrdersSheet(None)
        self.assertEqual(len(sheet.take_lines(self.data(), "E-1")), 1)
        with self.assertRaisesRegex(ValueError, "not an amount"):
            sheet.take_lines(self.data(asked="25"), "E-1")
        with self.assertRaisesRegex(ValueError, "twice"):
            sheet.take_lines(self.data(done="25.00"), "E-1")


if __name__ == "__main__":
    unittest.main()
