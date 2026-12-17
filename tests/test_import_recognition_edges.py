import io
import unittest

from aera.imports import recognize_format

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None


class RecognitionEdgeTests(unittest.TestCase):
    def test_empty_input_is_unknown_with_zero_confidence(self):
        self.assertEqual(recognize_format(b"").format, "unknown")
        self.assertEqual(recognize_format(b"").confidence, 0.0)

    def test_bom_only_input_is_unknown(self):
        result = recognize_format(b"\xef\xbb\xbf")
        self.assertEqual((result.format, result.confidence), ("unknown", 0.0))

    @unittest.skipIf(openpyxl is None, "openpyxl not installed; this is not a passing XLSX recognition test")
    def test_real_generated_workbook_with_xlsx_extension_is_excel(self):
        wb = openpyxl.Workbook()
        wb.active.append(["Date", "Amount"])
        buffer = io.BytesIO()
        wb.save(buffer)
        result = recognize_format(buffer.getvalue(), filename="statement.xlsx")
        self.assertEqual(result.format, "xlsx")
        self.assertGreaterEqual(result.confidence, 0.9)

    def test_text_with_a_comma_is_csv_below_auto_accept_threshold(self):
        result = recognize_format(b"Hello, this is prose and not a statement\n")
        self.assertEqual(result.format, "csv")
        self.assertLess(result.confidence, 0.9)
