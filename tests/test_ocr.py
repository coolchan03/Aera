"""Text recognition for receipts and PDF statements (owner decision 2026-12-24). Synthetic documents only."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from aera import bank_file_import, ocr

try:
    import pypdfium2  # noqa: F401
    from PIL import Image  # noqa: F401
    HAVE_PAGE_RENDER = True
except ImportError:  # optional OCR extras: requirements-ocr.txt / packaging/requirements-ocr.txt
    HAVE_PAGE_RENDER = False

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


class BundledOcrTests(unittest.TestCase):
    """A packaged build uses its own Tesseract and language data; an explicit setting still wins."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bundle = self.root / "tesseract"
        self.bundle.mkdir()
        (self.bundle / "tesseract.exe").write_bytes(b"MZ")
        (self.bundle / "tessdata").mkdir()
        (self.bundle / "tessdata" / "eng.traineddata").write_bytes(b"data")
        self.program = str(self.bundle / "tesseract.exe")

    def test_packaged_build_finds_its_own_tesseract_and_data(self):
        with mock.patch.object(ocr, "_bundle_roots", return_value=[self.root]), \
                mock.patch.dict(os.environ, {"AERA_TESSERACT": ""}):
            self.assertEqual(ocr.bundled_tesseract(), (self.program, str(self.bundle / "tessdata")))
            self.assertEqual(ocr.find_tesseract(), self.program)

    def test_explicit_tesseract_variable_wins_over_the_bundle(self):
        other = self.root / "other.exe"
        other.write_bytes(b"MZ")
        with mock.patch.object(ocr, "_bundle_roots", return_value=[self.root]), \
                mock.patch.dict(os.environ, {"AERA_TESSERACT": str(other)}):
            self.assertEqual(ocr.find_tesseract(), str(other))
        with mock.patch.object(ocr, "_bundle_roots", return_value=[self.root]), \
                mock.patch.dict(os.environ, {"AERA_TESSERACT": str(self.root / "missing.exe")}):
            self.assertEqual(ocr.find_tesseract(), "")

    def test_source_runs_have_no_bundle_folder(self):
        with mock.patch.object(sys, "frozen", False, create=True):
            self.assertEqual(ocr._bundle_roots(), [])

    def test_bundled_program_gets_its_own_tessdata_folder(self):
        with mock.patch.object(ocr, "_bundle_roots", return_value=[self.root]):
            env = ocr._tesseract_env(self.program)
            self.assertEqual(env["TESSDATA_PREFIX"], str(self.bundle / "tessdata"))
            with mock.patch.dict(os.environ, {}, clear=True):
                other = ocr._tesseract_env(str(self.root / "unrelated.exe"))
            self.assertNotIn("TESSDATA_PREFIX", other)

    def test_running_tesseract_passes_the_data_folder_and_reports_start_failures(self):
        done = subprocess.CompletedProcess([], 0, stdout=TSV.encode(), stderr=b"")
        with mock.patch.object(ocr, "find_tesseract", return_value=self.program), \
                mock.patch.object(ocr, "_bundle_roots", return_value=[self.root]), \
                mock.patch.object(ocr.subprocess, "run", return_value=done) as run:
            text, _confidence = ocr.image_text(b"picture")
        self.assertEqual(text.splitlines()[0], "Corner Bakery")
        self.assertEqual(run.call_args.kwargs["env"]["TESSDATA_PREFIX"], str(self.bundle / "tessdata"))
        self.assertEqual(run.call_args.kwargs["timeout"], 120)
        with mock.patch.object(ocr, "find_tesseract", return_value=self.program), \
                mock.patch.object(ocr.subprocess, "run", side_effect=subprocess.TimeoutExpired([], 120)):
            with self.assertRaisesRegex(ocr.OcrError, "too long"):
                ocr.image_text(b"picture")
        with mock.patch.object(ocr, "find_tesseract", return_value=self.program), \
                mock.patch.object(ocr.subprocess, "run", side_effect=OSError("missing")):
            with self.assertRaisesRegex(ocr.OcrError, "could not start"):
                ocr.image_text(b"picture")

    def test_install_hint_names_the_bundled_build(self):
        self.assertIn("Windows desktop build includes it", ocr.INSTALL_HINT)


@unittest.skipUnless(HAVE_PAGE_RENDER, "pypdfium2 and Pillow are not installed")
class StatementPageRenderingTests(unittest.TestCase):
    """Drawing a saved statement page or picture for the review window. Nothing is posted."""

    def test_a_text_pdf_page_is_drawn_as_png_with_its_page_count(self):
        data = text_pdf([["Page one line"], ["Page two line"]])
        png, page, pages = ocr.render_statement_page(data, "statement.pdf", 2)
        self.assertEqual(png[:4], b"\x89PNG")
        self.assertEqual((page, pages), (2, 2))
        self.assertEqual(ocr.pdf_page_count(data), 2)

    def test_a_rotated_pdf_page_still_renders(self):
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(text_pdf([["Turned page"]]))))
        writer.pages[0].rotate(90)
        out = io.BytesIO()
        writer.write(out)
        png, page, pages = ocr.render_statement_page(out.getvalue(), "turned.pdf", 1)
        self.assertEqual(png[:4], b"\x89PNG")
        self.assertEqual((page, pages), (1, 1))

    def test_page_number_outside_the_pdf_is_refused(self):
        data = text_pdf([["Only page"]])
        with self.assertRaisesRegex(ocr.OcrError, "Page 2 is not in this PDF"):
            ocr.render_statement_page(data, "statement.pdf", 2)
        with self.assertRaisesRegex(ocr.OcrError, "Page 0 is not in this PDF"):
            ocr.render_statement_page(data, "statement.pdf", 0)

    def test_empty_malformed_and_password_protected_pdfs_are_refused(self):
        with self.assertRaisesRegex(ocr.OcrError, "empty"):
            ocr.render_statement_page(b"", "statement.pdf")
        with self.assertRaisesRegex(ocr.OcrError, "can't be read"):
            ocr.render_statement_page(b"%PDF-1.4 synthetic", "statement.pdf")
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(text_pdf([["Secret"]]))))
        writer.encrypt("synthetic-password")
        out = io.BytesIO()
        writer.write(out)
        locked = out.getvalue()
        with self.assertRaisesRegex(ocr.OcrError, "password-protected"):
            ocr.render_statement_page(locked, "locked.pdf", 1)
        with self.assertRaisesRegex(ocr.OcrError, "password-protected"):
            ocr.pdf_pages(locked)

    def test_a_picture_is_turned_into_a_png_and_has_one_page(self):
        png, page, pages = ocr.render_statement_page(picture(["Corner Bakery", "TOTAL 11.88"]), "receipt.png", 1)
        self.assertEqual(png[:4], b"\x89PNG")
        self.assertEqual((page, pages), (1, 1))
        with self.assertRaisesRegex(ocr.OcrError, "only one page"):
            ocr.render_statement_page(png, "receipt.png", 2)
        with self.assertRaisesRegex(ocr.OcrError, "picture can't be read"):
            ocr.render_statement_page(b"not a picture", "receipt.png", 1)

    def test_a_blank_page_is_rendered_and_handed_to_ocr_with_its_confidence(self):
        from reportlab.pdfgen import canvas
        out = io.BytesIO()
        blank = canvas.Canvas(out)
        blank.showPage()
        blank.save()
        pages = ocr.pdf_pages(out.getvalue(), ocr=lambda png: ("02/03 FUEL STOP 40.00-", 0.81))
        self.assertEqual(pages, [{"page": 1, "text": "02/03 FUEL STOP 40.00-", "confidence": 0.81, "method": "ocr"}])


if __name__ == "__main__":
    unittest.main()
