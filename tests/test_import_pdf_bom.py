import unittest

from aera.imports import ImportFormatError, parse_pdf_statement, recognize_format


def make_text_pdf(lines):
    """Synthetic single-page text PDF with a Helvetica content stream (no real data)."""
    content_lines = ["BT /F1 10 Tf 40 760 Td 12 TL"]
    for line in lines:
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content_lines.append(f"({escaped}) Tj T*")
    content_lines.append("ET")
    stream = "\n".join(content_lines).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


class BomAndPdfRecognitionTests(unittest.TestCase):
    def test_utf8_bom_before_qif_header_is_still_recognized(self):
        self.assertEqual(recognize_format(b"\xef\xbb\xbf!Type:Bank\nD1/5/2026\n").format, "qif")

    def test_utf8_bom_before_ofx_header_is_still_recognized(self):
        result = recognize_format(b"\xef\xbb\xbfOFXHEADER:100\n<OFX>\n</OFX>\n", filename="a.ofx")
        self.assertEqual((result.format, result.confidence >= 0.9), ("ofx", True))

    def test_pdf_signature_is_recognized_for_manual_review_only(self):
        result = recognize_format(make_text_pdf(["2026-01-05 Synthetic deposit 125.25"]), filename="s.pdf")
        self.assertEqual(result.format, "pdf")
        self.assertLess(result.confidence, 0.9)


class PdfStatementParsingTests(unittest.TestCase):
    def test_text_pdf_rows_are_parsed_with_exact_amounts_and_hashes(self):
        data = make_text_pdf([
            "2026-01-05 Synthetic deposit 125.25",
            "2026-01-06 Synthetic fee -3.10",
        ])
        rows = parse_pdf_statement(data)
        self.assertEqual([r.fields["Amount"] for r in rows], ["125.25", "-3.10"])
        self.assertEqual(rows[0].fields["Date"], "2026-01-05")
        self.assertEqual(rows[1].fields["Description"], "Synthetic fee")
        self.assertNotEqual(rows[0].content_hash, rows[1].content_hash)

    def test_non_statement_text_lines_are_ignored(self):
        data = make_text_pdf(["Synthetic bank statement", "2026-01-05 Synthetic deposit 1.00"])
        self.assertEqual(len(parse_pdf_statement(data)), 1)

    def test_pdf_without_text_layer_fails_closed(self):
        with self.assertRaises(ImportFormatError):
            parse_pdf_statement(make_text_pdf([]))

    def test_non_pdf_bytes_are_rejected(self):
        with self.assertRaises(ImportFormatError):
            parse_pdf_statement(b"Date,Amount\n2026-01-05,1.00\n")


if __name__ == "__main__":
    unittest.main()
