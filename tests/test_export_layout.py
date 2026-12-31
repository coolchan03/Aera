import io
import unittest
from decimal import Decimal

from aera import checks, export


class Tests(unittest.TestCase):
    def test_spreadsheet_layout(self):
        import openpyxl
        data = export.to_xlsx([["Account", "Amount"], ["A rather long account name here", "1234.50"]], "T")
        sheet = openpyxl.load_workbook(io.BytesIO(data)).active
        self.assertTrue(sheet["A1"].font.bold)
        self.assertEqual(sheet["B2"].number_format, "#,##0.00")
        self.assertGreater(sheet.column_dimensions["A"].width, 30)

    def test_html_amounts_line_up_and_totals_are_bold(self):
        page = export.to_html([["Account", "Amount"], ["Total income", "5.00"]], "T")
        self.assertIn('<tr class="t"><td>Total income</td><td class="n">5.00</td></tr>', page)

    def test_positive_pay_payee_cannot_run_as_a_formula(self):
        check = checks.Check(1, "2026-03-01", "=HYPERLINK(1)", Decimal("5.00"), "issued")
        text = checks.positive_pay_csv(checks.CheckRegister("Bank", 2, (check,)))
        self.assertIn(",'=HYPERLINK(1),", text)


if __name__ == "__main__":
    unittest.main()
