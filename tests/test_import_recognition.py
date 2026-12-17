import unittest

from aera.imports import recognize_format


class RecognitionTests(unittest.TestCase):
    def test_ofx_header_is_recognized_with_high_confidence(self):
        result = recognize_format(b"OFXHEADER:100\nDATA:OFXSGML\n\n<OFX>\n</OFX>\n", filename="a.ofx")
        self.assertEqual(result.format, "ofx")
        self.assertGreaterEqual(result.confidence, 0.9)

    def test_qif_type_line_is_recognized(self):
        self.assertEqual(recognize_format(b"!Type:Bank\nD1/5/2026\n").format, "qif")

    def test_iif_header_is_recognized(self):
        self.assertEqual(recognize_format(b"!TRNS\tDATE\tACCNT\n").format, "iif")

    def test_comma_text_with_header_is_csv_with_moderate_confidence(self):
        result = recognize_format(b"Date,Description,Amount\n2026-01-05,x,1.00\n")
        self.assertEqual(result.format, "csv")
        self.assertLess(result.confidence, 0.9)

    def test_qfx_and_qbo_extensions_map_to_ofx_family(self):
        body = b"OFXHEADER:100\n<OFX>\n</OFX>\n"
        self.assertEqual(recognize_format(body, filename="x.qfx").format, "ofx")
        self.assertEqual(recognize_format(body, filename="x.qbo").format, "ofx")

    def test_zip_signature_with_xlsx_extension_is_recognized_as_excel(self):
        result = recognize_format(b"PK\x03\x04 synthetic", filename="statement.xlsx")
        self.assertEqual(result.format, "xlsx")
        self.assertGreaterEqual(result.confidence, 0.9)

    def test_zip_signature_without_a_spreadsheet_extension_is_not_guessed(self):
        result = recognize_format(b"PK\x03\x04 synthetic", filename="archive.zip")
        self.assertEqual((result.format, result.confidence), ("unknown", 0.0))

    def test_unrecognized_bytes_need_manual_review(self):
        result = recognize_format(b"\x00\x01\x02 binary")
        self.assertEqual(result.format, "unknown")
        self.assertEqual(result.confidence, 0.0)


if __name__ == "__main__":
    unittest.main()
