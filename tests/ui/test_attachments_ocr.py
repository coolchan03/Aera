"""Statement page viewer and attachments-page source list. Synthetic documents only; nothing is posted."""
import io
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QInputDialog, QPushButton

from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.attachments_page import AttachmentsPage
from aera.ui.shell import MainWindow
from aera.ui.statement_viewer import REVIEW_NOTE, StatementViewerDialog
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

try:
    import pypdfium2  # noqa: F401
    from PIL import Image  # noqa: F401
    HAVE_PAGE_RENDER = True
except ImportError:  # optional OCR extras that the Windows build installs
    HAVE_PAGE_RENDER = False

APP = QApplication.instance() or QApplication([])


def statement_pdf():
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=letter)
    for lines in (["Example Bank statement", "01/05 COFFEE SHOP 4.50- 995.50", "01/09 PAYROLL 1,200.00 2,195.50"],
                  ["01/20 RENT (900.00) 1,295.50", "Ending balance 1,295.50"]):
        for index, line in enumerate(lines):
            page.drawString(72, 720 - 16 * index, line)
        page.showPage()
    page.save()
    return out.getvalue()


def picture_png():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (320, 180), "white").save(out, "PNG")
    return out.getvalue()


def extracted_pages():
    return [
        {"page": 1, "text": "Example Bank statement\n01/05 COFFEE SHOP 4.50-\n01/09 PAYROLL 1,200.00",
         "confidence": 1.0, "method": "text"},
        {"page": 2, "text": "01/20 RENT (900.00)", "confidence": 0.81, "method": "ocr"},
    ]


@unittest.skipUnless(HAVE_PAGE_RENDER, "pypdfium2 and Pillow are not installed")
class AttachmentsStatementSourcesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        engine = ControlledLedgerEngine()
        self.win = MainWindow(self.folder / "config", engine=engine)
        self.addCleanup(self.win.close)
        self.ws = self.win.workspace = services.create_company(self.folder / "S.aera", "S", engine)
        rows = entry_service.accounts(self.ws)
        bank = {name: identity for identity, name, _kind in rows}["Operating bank"]
        counts = services.import_bank_file(self.ws, statement_pdf(), "statement.pdf", bank_account_id=bank,
                                           granted_by="Alex", mapping={"year": "2026"})
        self.assertEqual(counts["added"], 3)
        self.store = CompanyStore(self.ws.path)
        self.page = AttachmentsPage(self.win)

    def test_the_page_has_a_statement_pages_button(self):
        labels = [button.text() for button in self.page.findChildren(QPushButton)]
        self.assertIn("Statement pages...", labels)

    def test_statement_sources_lists_each_imported_line_with_its_page(self):
        sources = self.page.statement_sources()
        self.assertEqual(len(sources), 3)
        self.assertEqual([source["page"] for source in sources], [1, 1, 2])
        self.assertTrue(all(source["attachment_id"] for source in sources))
        self.assertTrue(all(source["provider_id"].startswith("pdf:") for source in sources))
        self.assertIn("COFFEE SHOP", sources[0]["label"])
        self.assertIn("-4.50", sources[0]["label"])
        self.assertIn("page 2", sources[2]["label"])
        self.assertEqual(sources[2]["line"], {"date": "2026-01-20", "description": "RENT", "amount": "-900.00"})

    def test_choosing_a_statement_line_opens_the_kept_pdf_at_that_page(self):
        source = next(item for item in self.page.statement_sources() if item["page"] == 2)
        before = load_state(self.store).get("bank_lines")
        with mock.patch.object(QInputDialog, "getItem", return_value=(source["label"], True)), \
                mock.patch.object(StatementViewerDialog, "exec", return_value=0):
            self.page.open_statement_pages()
        dialog = self.page.last_statement_dialog
        self.assertIsInstance(dialog, StatementViewerDialog)
        self.assertEqual(dialog.file_name, "statement.pdf")
        self.assertEqual(dialog.page, 2)
        self.assertEqual(dialog.page_label.text(), "Page 2 of 2")
        self.assertEqual(dialog.image_bytes[:4], b"\x89PNG")
        self.assertEqual(dialog.image_error, "")
        self.assertFalse(dialog.image_label.pixmap().isNull())
        self.assertIn("RENT", dialog.line_label.text())
        self.assertIn("-900.00", dialog.line_label.text())
        self.assertIn(source["provider_id"], dialog.source_label.text())
        self.assertEqual(dialog.review_note.text(), REVIEW_NOTE)
        self.assertIn("does not post", self.page.notice.text())
        self.assertEqual(load_state(self.store).get("bank_lines"), before)

    def test_other_statement_attachments_open_at_page_one_and_text_files_are_not_listed(self):
        services.add_attachment(self.ws, "tx-1", "scan.pdf", statement_pdf())
        services.add_attachment(self.ws, "tx-1", "receipt.png", picture_png())
        services.add_attachment(self.ws, "tx-1", "note.txt", b"synthetic note")
        sources = self.page.statement_sources()
        labels = [source["label"] for source in sources]
        self.assertTrue(any(label.startswith("Attachment: scan.pdf") for label in labels))
        self.assertTrue(any(label.startswith("Attachment: receipt.png") for label in labels))
        self.assertFalse(any("note.txt" in label for label in labels))
        extra = next(source for source in sources if source["label"].startswith("Attachment: scan.pdf"))
        self.assertEqual((extra["page"], extra["provider_id"], extra["line"]), (1, "", None))

    def test_no_saved_statements_sets_a_helpful_notice(self):
        with mock.patch.object(services, "list_bank_imports", return_value=[]), \
                mock.patch.object(services, "list_attachments", return_value=[]):
            self.assertEqual(self.page.statement_sources(), [])
            self.page.open_statement_pages()
        self.assertIn("No statement pages are saved yet", self.page.notice.text())


@unittest.skipUnless(HAVE_PAGE_RENDER, "pypdfium2 and Pillow are not installed")
class StatementViewerTests(unittest.TestCase):
    def test_viewer_shows_a_pdf_page_at_the_requested_page(self):
        dialog = StatementViewerDialog(data=statement_pdf(), file_name="statement.pdf", page=2)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.file_name, "statement.pdf")
        self.assertEqual(dialog.page_label.text(), "Page 2 of 2")
        self.assertEqual(dialog.image_bytes[:4], b"\x89PNG")
        self.assertEqual(dialog.image_error, "")
        self.assertFalse(dialog.image_label.pixmap().isNull())
        self.assertTrue(dialog.previous.isEnabled())
        self.assertFalse(dialog.next.isEnabled())
        self.assertIn("has not been read", dialog.confidence_label.text())
        dialog.go_to_page(1)
        self.assertEqual(dialog.page_label.text(), "Page 1 of 2")
        self.assertFalse(dialog.previous.isEnabled())
        self.assertTrue(dialog.next.isEnabled())

    def test_read_page_shows_text_method_confidence_and_lines(self):
        dialog = StatementViewerDialog(
            data=statement_pdf(), file_name="statement.pdf", page=2,
            line={"date": "2026-01-20", "description": "RENT", "amount": "-900.00"},
            provider_id="pdf:2:abc:1", extract=lambda _data: extracted_pages())
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.lines_table.rowCount(), 0)
        dialog.read_page()
        self.assertIn("OCR (Tesseract)", dialog.confidence_label.text())
        self.assertIn("81%", dialog.confidence_label.text())
        self.assertIn("RENT", dialog.text.toPlainText())
        self.assertEqual(dialog.lines_table.rowCount(), 1)
        self.assertEqual([dialog.lines_table.item(0, column).text() for column in range(3)],
                         ["2026-01-20", "RENT", "-900.00"])
        self.assertIn("does not post", dialog.notice.text())
        self.assertIn("Bank review", dialog.notice.text())
        dialog.go_to_page(1)
        self.assertIn("PDF text layer", dialog.confidence_label.text())
        self.assertIn("100%", dialog.confidence_label.text())
        self.assertEqual(dialog.lines_table.rowCount(), 2)
        self.assertEqual(dialog.lines_table.item(0, 1).text(), "COFFEE SHOP")
        self.assertEqual(dialog.lines_table.item(0, 2).text(), "-4.50")

    def test_low_confidence_is_marked(self):
        pages = extracted_pages()
        pages[1]["confidence"] = 0.55
        dialog = StatementViewerDialog(
            data=statement_pdf(), file_name="statement.pdf", page=2, line={"date": "2026-01-20"},
            extract=lambda _data: pages)
        self.addCleanup(dialog.close)
        dialog.read_page()
        self.assertIn("55%", dialog.confidence_label.text())
        self.assertIn("Low confidence", dialog.confidence_label.text())

    def test_a_password_protected_pdf_shows_the_reason_and_is_not_read(self):
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(statement_pdf())))
        writer.encrypt("synthetic-password")
        out = io.BytesIO()
        writer.write(out)
        dialog = StatementViewerDialog(data=out.getvalue(), file_name="locked.pdf", page=1)
        self.addCleanup(dialog.close)
        self.assertIn("password-protected", dialog.image_error)
        self.assertTrue(dialog.image_label.pixmap().isNull())
        self.assertIn("Page not shown", dialog.image_label.text())
        self.assertEqual(dialog.page_count, 0)
        dialog.read_page()
        self.assertIn("Not read:", dialog.notice.text())
        self.assertIn("password-protected", dialog.notice.text())
        self.assertEqual(dialog.lines_table.rowCount(), 0)

    def test_a_damaged_pdf_shows_the_reason(self):
        dialog = StatementViewerDialog(data=b"%PDF-1.4 synthetic", file_name="bad.pdf", page=1)
        self.addCleanup(dialog.close)
        self.assertIn("can't be read", dialog.image_error)
        self.assertTrue(dialog.image_label.pixmap().isNull())
        dialog.read_page()
        self.assertIn("Not read:", dialog.notice.text())
        self.assertEqual(dialog.lines_table.rowCount(), 0)

    def test_a_picture_opens_at_page_one_and_reads_with_confidence(self):
        dialog = StatementViewerDialog(
            data=picture_png(), file_name="receipt.png", page=1,
            extract=lambda _data: [{"page": 1, "text": "Corner Bakery\n03/14/2026\nTOTAL 11.88",
                                    "confidence": 0.9, "method": "ocr"}])
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.page_label.text(), "Page 1 of 1")
        self.assertEqual(dialog.image_bytes[:4], b"\x89PNG")
        self.assertFalse(dialog.previous.isEnabled())
        self.assertFalse(dialog.next.isEnabled())
        dialog.read_page()
        self.assertIn("OCR (Tesseract)", dialog.confidence_label.text())
        self.assertIn("90%", dialog.confidence_label.text())
        self.assertIn("TOTAL 11.88", dialog.text.toPlainText())
        self.assertEqual(dialog.lines_table.rowCount(), 0)

    def test_a_damaged_picture_shows_the_reason(self):
        dialog = StatementViewerDialog(data=b"not a picture", file_name="receipt.png", page=1)
        self.addCleanup(dialog.close)
        self.assertIn("picture can't be read", dialog.image_error)
        self.assertTrue(dialog.image_label.pixmap().isNull())


if __name__ == "__main__":
    unittest.main()
