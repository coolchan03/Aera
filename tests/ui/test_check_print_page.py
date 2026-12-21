import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.company import CompanyService
from aera.ui import services
from aera.ui.check_print_page import CheckPrintPage
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class CheckPrintPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.path = Path(self.folder.name) / "checks.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Checks")

    def _open(self):
        workspace = services.open_company(self.path, None)
        self.win._open(workspace)
        page = CheckPrintPage(self.win)
        page.payee.setText("Synthetic Vendor")
        page.amount.setText("123.50")
        page.voucher_account.setText("Office expense")
        page.voucher_description.setText("Synthetic supply purchase")
        return page

    def test_no_company_refuses(self):
        page = CheckPrintPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertFalse(page.do_print(Path(self.folder.name) / "x.pdf"))

    def test_stock_choice_updates_fields_table(self):
        page = self._open()
        names = [page.fields_table.item(r, 0).text() for r in range(page.fields_table.rowCount())]
        self.assertIn("date", names)
        self.assertIn("payee", names)
        self.assertGreaterEqual(page.stock.count(), 4)
        page.stock.setCurrentIndex(1)
        self.assertIn("middle", page.description.text())
        date_row = names.index("date")
        self.assertTrue(page.fields_table.item(date_row, 1).text())

    def test_print_writes_pdf_without_saving_company(self):
        page = self._open()
        target = Path(self.folder.name) / "check.pdf"
        self.assertTrue(page.do_print(target))
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertIn("Nothing was saved in the company file", page.notice.text())
        self.assertEqual(page.book.register.checks[0].number, 1001)
        self.assertEqual(page.book.register.checks[0].amount, page.book.vouchers[0].amount)

    def test_bad_amount_refused_and_no_file(self):
        page = self._open()
        page.amount.setText("abc")
        target = Path(self.folder.name) / "bad.pdf"
        self.assertFalse(page.do_print(target))
        self.assertIn("Not printed", page.notice.text())
        self.assertFalse(target.exists())

    def test_bad_date_and_missing_payee_refused(self):
        page = self._open()
        page.date.setText("12/19/2026")
        self.assertFalse(page.do_print(Path(self.folder.name) / "a.pdf"))
        self.assertIn("YYYY-MM-DD", page.notice.text())
        page.date.setText("2026-12-19")
        page.payee.setText("")
        self.assertFalse(page.do_print(Path(self.folder.name) / "b.pdf"))
        self.assertIn("payee is required", page.notice.text())

    def test_alignment_preview_save_reload_and_reset(self):
        page = self._open()
        original = page.fields_table.item(0, 1).text()
        page.align_x.setValue(2.5)
        page.align_y.setValue(-1.0)
        page.align_scale.setValue(99.0)
        moved = page.fields_table.item(0, 1).text()
        self.assertNotEqual(original, moved)
        saved = page.do_save_alignment()
        self.assertIsNotNone(saved)
        self.assertIn("Alignment saved", page.notice.text())
        second = CheckPrintPage(self.win)
        self.assertAlmostEqual(second.align_x.value(), 2.5)
        self.assertAlmostEqual(second.align_y.value(), -1.0)
        self.assertAlmostEqual(second.align_scale.value(), 99.0)
        self.assertIsNotNone(second.do_reset_alignment())
        self.assertAlmostEqual(second.align_x.value(), 0.0)
        self.assertAlmostEqual(second.align_scale.value(), 100.0)
        self.assertIn("reset to the template", second.notice.text())
