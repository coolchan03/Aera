"""Banking page: open the kept PDF statement page behind an imported line. Review only; synthetic data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import io
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.bank_review import read_book
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.banking import BankingPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

try:
    import pypdfium2  # noqa: F401
    from PIL import Image  # noqa: F401
    HAVE_PAGE_RENDER = True
except ImportError:
    HAVE_PAGE_RENDER = False

APP = QApplication.instance() or QApplication([])
MAPPING = {"name": "b", "fields": {"date": "Date", "payee": "Payee", "amount": "Amount"}}
CSV = b"Date,Payee,Amount\n2026-02-03,Supplies,-25.00\n"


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


@unittest.skipUnless(HAVE_PAGE_RENDER, "pypdfium2 and Pillow are needed to draw statement pages")
class BankingStatementPageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = ControlledLedgerEngine()
        self.win = MainWindow(Path(folder.name) / "config", engine=engine)
        self.addCleanup(self.win.close)
        self.ws = self.win.workspace = services.create_company(Path(folder.name) / "S.aera", "S", engine)
        self.ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        self.pdf = text_pdf([["Example Bank statement", "01/05 COFFEE SHOP 4.50- 995.50"],
                             ["01/20 RENT (900.00) 1,295.50", "Ending balance 1,295.50"]])
        services.import_bank_file(self.ws, self.pdf, "s.pdf", bank_account_id=self.ids["Operating bank"],
                                  granted_by="Alex", mapping={"year": "2026"})
        services.import_bank_file(self.ws, CSV, "b.csv", bank_account_id=self.ids["Operating bank"],
                                  granted_by="Alex", mapping=MAPPING)
        self.lines = read_book(CompanyStore(self.ws.path)).lines
        self.rent = next(line.provider_id for line in self.lines if line.provider_id.startswith("pdf:2:"))
        self.csv_line = next(line.provider_id for line in self.lines if line.provider_id.startswith("csv"))
        self.page = BankingPage(self.win)
        self.page.workspace  # property comes from the window

    def test_selected_pdf_line_opens_its_page_and_reads_the_text_layer_without_posting(self):
        before_postings = services.read_postings_for(self.ws)
        before_book = read_book(CompanyStore(self.ws.path))
        dialog = self.page.open_statement_page(self.rent, execute=False)
        self.assertIsNotNone(dialog)
        self.addCleanup(dialog.close)
        self.assertEqual((dialog.page, dialog.page_count), (2, 2))
        self.assertEqual(dialog.provider_id, self.rent)
        self.assertEqual(dialog.line["amount"], "-900.00")
        self.assertIn("does not post", self.page.notice.text())
        self.assertIn("Edit line in Bank review", dialog.review_note.text())
        self.assertFalse(dialog.image_error, dialog.image_error)
        self.assertTrue(dialog.image_bytes.startswith(b"\x89PNG"))
        dialog.read_page()
        self.assertIn("PDF text layer", dialog.confidence_label.text())
        self.assertIn("100%", dialog.confidence_label.text())
        self.assertIn("RENT", dialog.text.toPlainText())
        self.assertIn("Edit line in Bank review", dialog.notice.text())
        rows = [dialog.lines_table.item(r, 1).text() for r in range(dialog.lines_table.rowCount())]
        self.assertIn("RENT", rows)
        self.assertEqual(services.read_postings_for(self.ws), before_postings)
        after_book = read_book(CompanyStore(self.ws.path))
        self.assertEqual([(l.provider_id, l.status) for l in after_book.lines],
                         [(l.provider_id, l.status) for l in before_book.lines])

    def test_a_line_without_a_kept_pdf_statement_says_so_and_opens_nothing(self):
        self.assertIsNone(self.page.open_statement_page(self.csv_line, execute=False))
        self.assertIn("no kept PDF statement page", self.page.notice.text())


if __name__ == "__main__":
    unittest.main()
