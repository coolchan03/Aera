import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QTableWidget

from aera import bank_file_import
from aera.bank_review import read_book
from aera.storage import CompanyStore
from aera.ui.banking import BankFilePreviewDialog, BankingPage, ColumnMappingDialog
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "bank_import"


def fixture(name):
    return (FIXTURES / name).read_bytes()


class BankingFileImportUiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.load_demo_company()
        self.win.open_page("banking")
        self.page = self.win.tabs.currentWidget()
        self.assertIsInstance(self.page, BankingPage)
        self.store = CompanyStore(self.win.workspace.path)

    def _lines(self):
        book = read_book(self.store)
        return [] if book is None else book.lines

    def _confirm_preview(self):
        return mock.patch.object(BankFilePreviewDialog, "exec", return_value=QDialog.Accepted)

    def test_import_button_is_on_the_banking_page(self):
        self.assertIn("Import bank file...", self.page.buttons)
        self.assertIn("Paste from clipboard...", self.page.buttons)

    def test_ofx_file_from_dialog_imports_after_preview_and_lists_lines(self):
        path = str(FIXTURES / "sample.ofx")
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(path, "")), \
                mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                self._confirm_preview():
            self.page._on_import_file()
        self.assertEqual(len(self._lines()), 2)
        table = self.page.findChildren(QTableWidget)[0]
        self.assertEqual(table.rowCount(), 2)
        self.assertIn("File import complete", self.page.notice.text())

    def test_cancelled_preview_imports_nothing(self):
        with mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                mock.patch.object(BankFilePreviewDialog, "exec", return_value=QDialog.Rejected):
            self.page.import_bytes(fixture("sample.qif"), "sample.qif")
        self.assertEqual(self._lines(), [])
        self.assertIn("Nothing was imported", self.page.notice.text())

    def test_unknown_format_asks_user_to_pick(self):
        with mock.patch.object(bank_file_import, "resolve_format", return_value=None), \
                mock.patch.object(QInputDialog, "getItem", return_value=("qif", True)) as ask, \
                mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                self._confirm_preview():
            self.page.import_bytes(fixture("sample.qif"), "data.txt")
        ask.assert_called_once()
        self.assertEqual(len(self._lines()), 2)

    def test_csv_without_saved_mapping_shows_mapping_dialog_then_saves_mapping(self):
        with mock.patch.object(ColumnMappingDialog, "exec", return_value=QDialog.Accepted) as mapping_dialog, \
                mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                self._confirm_preview():
            self.page.import_bytes(fixture("sample.csv"), "sample.csv")
        mapping_dialog.assert_called_once()
        self.assertEqual(len(self._lines()), 2)
        saved = bank_file_import.saved_mapping(self.store, BANK)
        self.assertEqual(saved.fields, {"date": "Date", "payee": "Payee", "amount": "Amount"})

    def test_csv_with_saved_mapping_skips_mapping_dialog(self):
        bank_file_import.save_mapping(self.store, BANK,
                                      bank_file_import.ColumnMapping("bank-file", {"date": "Date",
                                                                                  "payee": "Payee",
                                                                                  "amount": "Amount"}))
        with mock.patch.object(ColumnMappingDialog, "exec") as mapping_dialog, \
                mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                self._confirm_preview():
            self.page.import_bytes(fixture("sample.csv"), "sample.csv")
        mapping_dialog.assert_not_called()
        self.assertEqual(len(self._lines()), 2)

    def test_importing_the_same_file_twice_shows_nothing_added(self):
        with mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                self._confirm_preview():
            self.page.import_bytes(fixture("sample.ofx"), "sample.ofx")
            self.page.import_bytes(fixture("sample.ofx"), "sample.ofx")
        self.assertEqual(len(self._lines()), 2)
        self.assertIn("added 0", self.page.notice.text())
        self.assertIn("already known 2", self.page.notice.text())

    def test_malformed_csv_is_refused_with_row_number_and_nothing_written(self):
        bank_file_import.save_mapping(self.store, BANK,
                                      bank_file_import.ColumnMapping("bank-file", {"date": "Date",
                                                                                  "payee": "Payee",
                                                                                  "amount": "Amount"}))
        with mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                mock.patch.object(BankFilePreviewDialog, "exec") as preview:
            self.page.import_bytes(fixture("malformed.csv"), "malformed.csv")
        preview.assert_not_called()
        self.assertIn("line 3", self.page.notice.text())
        self.assertIn("Nothing was imported", self.page.notice.text())
        self.assertEqual(self._lines(), [])

    def test_pdf_is_refused_as_unsupported(self):
        with mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK):
            self.page.import_bytes(b"%PDF-1.4 synthetic", "statement.pdf")
        self.assertIn("Nothing was imported", self.page.notice.text())
        self.assertEqual(self._lines(), [])

    def test_xlsx_file_imports_after_mapping_and_preview(self):
        import io
        from datetime import date
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        for row in (["Date", "Payee", "Amount"],
                    [date(2026, 1, 5), "Synthetic Cafe", -12.5],
                    [date(2026, 1, 6), "Synthetic Client", 250]):
            sheet.append(row)
        stream = io.BytesIO()
        workbook.save(stream)
        with mock.patch.object(ColumnMappingDialog, "exec", return_value=QDialog.Accepted) as mapping_dialog, \
                mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                self._confirm_preview():
            self.page.import_bytes(stream.getvalue(), "statement.xlsx")
        mapping_dialog.assert_called_once()
        self.assertEqual(len(self._lines()), 2)
        self.assertIn("File import complete", self.page.notice.text())
        self.assertEqual(bank_file_import.saved_mapping(self.store, BANK).fields,
                         {"date": "Date", "payee": "Payee", "amount": "Amount"})

    def test_clipboard_text_imports_after_mapping_and_preview(self):
        APP.clipboard().setText("Date\tPayee\tAmount\n2026-01-05\tSynthetic Cafe\t-12.50\n"
                                "2026-01-06\tSynthetic Client\t250.00\n")
        with mock.patch.object(ColumnMappingDialog, "exec", return_value=QDialog.Accepted), \
                mock.patch.object(BankingPage, "_choose_bank_account", return_value=BANK), \
                self._confirm_preview():
            self.page._on_paste_clipboard()
        self.assertEqual(len(self._lines()), 2)
        self.assertIn("File import complete", self.page.notice.text())

    def test_empty_clipboard_is_refused(self):
        APP.clipboard().clear()
        self.page._on_paste_clipboard()
        self.assertIn("clipboard is empty", self.page.notice.text())
        self.assertEqual(self._lines(), [])


if __name__ == "__main__":
    unittest.main()
