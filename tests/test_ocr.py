"""Text recognition for receipts and PDF statements (owner decision 2026-12-24). Synthetic documents only."""
import io
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import bank_file_import, ocr
from aera.storage import CompanyStore
from aera.ui import services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


def text_pdf(pages):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=letter)
    for lines in pages:
        for i, line in enumerate(lines):
            page.drawString(72, 720 - 16 * i, line)
        page.showPage()
    page.save()
    return out.getvalue()


def picture(lines):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (1400, 80 + 70 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    for i, line in enumerate(lines):
        draw.text((40, 40 + 70 * i), line, fill="black", font=font)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


TSV = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
       "5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t96\tCorner\n5\t1\t1\t1\t1\t2\t0\t0\t1\t1\t90\tBakery\n"
       "5\t1\t1\t1\t2\t1\t0\t0\t1\t1\t88\t03/14/2026\n"
       "5\t1\t1\t1\t3\t1\t0\t0\t1\t1\t80\tSubtotal\t\n5\t1\t1\t1\t3\t2\t0\t0\t1\t1\t80\t11.00\n"
       "5\t1\t1\t1\t4\t1\t0\t0\t1\t1\t94\tTOTAL\n5\t1\t1\t1\t4\t2\t0\t0\t1\t1\t92\t$11.88\n")


class ReceiptTests(unittest.TestCase):
    def test_fields_come_from_the_recognized_text_with_how_sure(self):
        text, confidence = ocr.image_text(b"png", run=lambda args: TSV)
        self.assertEqual(text, "Corner Bakery\n03/14/2026\nSubtotal 11.00\nTOTAL $11.88")
        self.assertAlmostEqual(confidence, (96 + 90 + 88 + 80 + 80 + 94 + 92) / 7 / 100)
        fields = ocr.receipt_fields(text, confidence)
        self.assertEqual((fields["vendor"], fields["date"], fields["total"]), ("Corner Bakery", "2026-03-14", "11.88"))
        self.assertEqual(fields["notes"], [])

    def test_missing_fields_are_left_empty_and_said(self):
        fields = ocr.receipt_fields("Thank you\n4.00\n9.50")
        self.assertEqual((fields["date"], fields["total"]), ("", "9.50"))
        self.assertIn("No line says Total; the largest amount was taken.", fields["notes"])
        self.assertIn("No date was found.", fields["notes"])

    def test_amount_forms(self):
        self.assertEqual([ocr.money(t) for t in ("1,234.56", "$12.00", "(5.00)", "5.00-")],
                         [D("1234.56"), D("12.00"), D("-5.00"), D("-5.00")])

    @unittest.skipUnless(ocr.find_tesseract(), "Tesseract is not installed here")
    def test_tesseract_reads_a_real_picture(self):
        fields = ocr.receipt_fields(*ocr.image_text(picture(["Corner Bakery", "03/14/2026", "TOTAL 11.88"])))
        self.assertEqual((fields["date"], fields["total"]), ("2026-03-14", "11.88"))
        self.assertGreater(fields["confidence"], 0.5)


class StatementTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "S.aera", "S", ControlledLedgerEngine())
        from aera.ui import entry_service
        self.bank = {n: i for i, n, _k in entry_service.accounts(self.ws)}["Operating bank"]

    def test_a_text_pdf_statement_is_imported_and_each_line_keeps_its_page(self):
        data = text_pdf([["Example Bank statement", "01/05 COFFEE SHOP 4.50- 995.50", "01/09 PAYROLL 1,200.00 2,195.50"],
                         ["01/20 RENT (900.00) 1,295.50", "Ending balance 1,295.50"]])
        preview = bank_file_import.inspect_file(data, "s.pdf", "pdf", {"year": "2026"})
        self.assertEqual(preview.sample, (("2026-01-05", "-4.50", "COFFEE SHOP", "1"),
                                          ("2026-01-09", "1200.00", "PAYROLL", "1"),
                                          ("2026-01-20", "-900.00", "RENT", "2")))
        counts = services.import_bank_file(self.ws, data, "s.pdf", bank_account_id=self.bank, granted_by="Alex",
                                           mapping={"year": "2026"})
        self.assertEqual(counts["added"], 3)
        store = CompanyStore(self.ws.path)
        rent = next(i for i in services.list_bank_imports(self.ws)[0]["provider_ids"] if i.startswith("pdf:2:"))
        source = bank_file_import.line_source(store, rent)
        self.assertEqual(source["page"], 2)
        self.assertEqual(services.read_attachment(self.ws, source["attachment_id"])[1], data)

    def test_a_scanned_page_is_read_by_ocr_and_the_year_is_needed(self):
        from reportlab.pdfgen import canvas
        out = io.BytesIO()
        blank = canvas.Canvas(out)
        blank.showPage()
        blank.save()
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            self.skipTest("pypdfium2 is not installed")
        lines = bank_file_import.parse_file(out.getvalue(), "pdf", {"year": "2026"},
                                            ocr=lambda png: ("02/03 FUEL STOP 40.00-", 0.81))
        self.assertEqual([(l.date, l.amount, l.description) for l in lines], [("2026-02-03", D("-40.00"), "FUEL STOP")])
        with self.assertRaisesRegex(bank_file_import.BankFileError, "statement's year"):
            bank_file_import.parse_file(out.getvalue(), "pdf", {})


if __name__ == "__main__":
    unittest.main()
