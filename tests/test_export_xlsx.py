import io
import unittest
from decimal import Decimal as D

from aera.export import to_xlsx, ExportDependencyError

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None

ROWS = [["Section", "Account", "Amount"], ["Income", "Sales, \"main\" <b>", "500.00"], ["Net income", "", "496.90"]]


@unittest.skipIf(openpyxl is None, "openpyxl not installed; this is not a passing XLSX test")
class XlsxExportTests(unittest.TestCase):
    def load(self):
        return openpyxl.load_workbook(io.BytesIO(to_xlsx(ROWS, title="P&L"))).active

    def test_labels_and_text_round_trip(self):
        ws = self.load()
        self.assertEqual(ws["A1"].value, "Section")
        self.assertEqual(ws["B2"].value, 'Sales, "main" <b>')

    def test_amounts_are_numeric_and_exact_to_the_cent(self):
        ws = self.load()
        self.assertEqual(D(str(ws["C2"].value)), D("500.00"))
        self.assertEqual(D(str(ws["C3"].value)), D("496.90"))
        self.assertIsInstance(ws["C2"].value, (int, float))

    def test_blank_cells_stay_blank(self):
        self.assertIsNone(self.load()["B3"].value)

    def test_sheet_title_is_set(self):
        self.assertEqual(self.load().title, "P&L")


class MissingDependencyTests(unittest.TestCase):
    def test_error_type_exists_for_fail_closed_behavior(self):
        self.assertTrue(issubclass(ExportDependencyError, RuntimeError))


if __name__ == "__main__":
    unittest.main()
