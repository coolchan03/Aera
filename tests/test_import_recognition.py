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

    def test_unrecognized_bytes_need_manual_review(self):
        result = recognize_format(b"\x00\x01\x02 binary")
        self.assertEqual(result.format, "unknown")
        self.assertEqual(result.confidence, 0.0)


if __name__ == "__main__":
    unittest.main()
