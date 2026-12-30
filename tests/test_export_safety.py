"""Titles with characters Excel refuses, and text that a spreadsheet would run as a formula."""
import io
import unittest

import openpyxl

from aera.export import to_csv, to_xlsx

ROWS = [["Name", "Amount"], ["=1+1", "-5.00"], ["@cmd", "2.00"]]


class Tests(unittest.TestCase):
    def test_a_colon_in_the_title_is_accepted(self):
        sheet = openpyxl.load_workbook(io.BytesIO(to_xlsx(ROWS, "Acme: Invoice INV-1 [copy]/2"))).active
        self.assertNotIn(":", sheet.title)
        self.assertEqual((sheet["A2"].value, sheet["A2"].data_type, sheet["B2"].value), ("=1+1", "s", -5.0))

    def test_csv_text_is_not_a_formula_and_numbers_stay_numbers(self):
        self.assertEqual(to_csv(ROWS), "Name,Amount\n'=1+1,-5.00\n'@cmd,2.00\n")


if __name__ == "__main__":
    unittest.main()
