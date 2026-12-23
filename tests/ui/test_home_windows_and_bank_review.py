"""Home, several windows at once, the account box, and adding bank lines from the review screen."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMdiArea

from aera import bank_review, list_status
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.banking import BankFilePreviewDialog
from aera.ui.sample_company import create
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = ControlledLedgerEngine()
        self.win = MainWindow(Path(folder.name) / "config", engine=engine)
        self.addCleanup(self.win.close)
        self.win._open(create(Path(folder.name) / "Sample.aera", engine))
        self.ws = self.win.workspace
        self.store = CompanyStore(self.ws.path)

    def open(self, key):
        self.win.open_page(key)
        return self.win.tabs.currentWidget()

    def test_home_opens_first_with_bank_lines_workflow_and_balances(self):
        home = self.win.tabs.currentWidget()
        self.assertEqual(home.objectName(), "home")
        waiting = services.read_home(self.ws, "2026-12-31")["to_review"]
        self.assertGreater(waiting, 0)
        self.assertIn(f"{waiting} transactions to review", home.bank_text.text())
        self.assertGreater(home.balances.rowCount(), 0)
        for label, button in list(home.steps.items()):
            button.click()
            self.assertNotEqual(self.win.tabs.currentWidget(), None, label)
        home.bank_button.click()
        self.assertEqual(self.win.tabs.currentWidget().objectName(), "banking")

    def test_several_windows_side_by_side_including_two_of_one_screen(self):
        first = self.open("reports")
        self.open("accounts")
        self.win.tabs.show_windows("tile")
        self.assertEqual(self.win.tabs.viewMode(), QMdiArea.SubWindowView)
        self.win.tabs.setCurrentWidget(first)
        self.win.open_another()
        reports = [p for p in self.win.tabs.pages() if p.objectName() == "reports"]
        self.assertEqual(len(reports), 2)
        out = self.win.tabs.move_to_own_window(first)
        self.assertEqual(len([p for p in self.win.tabs.pages() if p.objectName() == "reports"]), 2)
        out.close()
        self.assertNotIn(first, self.win.tabs.pages())
        self.win.tabs.show_tabs()
        self.win.tabs.clear()
        self.assertEqual(self.win.tabs.count(), 0)

    def test_a_bank_line_is_categorised_and_added_in_place(self):
        page = self.open("banking")
        before = page.table.rowCount()
        provider = page.table.item(0, 0).data(Qt.UserRole)
        picker, button = page.table.cellWidget(0, 4), page.table.cellWidget(0, 5)
        self.assertEqual(button.text(), "Add")
        self.assertFalse(button.isEnabled())
        choice = next(a for a, _n, kind in entry_service.accounts(self.ws) if kind == "EXPENSE")
        picker.setCurrentIndex(picker.findData(choice))
        picker.activated.emit(picker.currentIndex())
        self.assertTrue(button.isEnabled())
        button.click()
        self.assertEqual(page.table.rowCount(), before - 1)
        line = bank_review.read_book(self.store).line(provider)
        self.assertEqual((line.status, line.category_account_id), ("posted", choice))

    def test_typed_text_that_is_no_account_never_replaces_the_choice(self):
        picker = self.open("banking").table.cellWidget(0, 4)
        picker.lineEdit().setText("not an account")
        picker.lineEdit().editingFinished.emit()
        self.assertEqual((picker.currentText(), picker.account_id()), ("", None))

    def test_merge_and_inactive_from_the_chart(self):
        page = self.open("accounts")
        banks = [a for a, _n, kind in entry_service.accounts(self.ws) if kind == "EXPENSE"][:2]
        page.do_set_active(banks[0], False)
        self.assertIn(banks[0], list_status.inactive(self.store, "accounts"))
        self.assertIn("its last transaction" if services.account_closing(self.ws, banks[0])["last"] else "inactive",
                      page.notice.text())
        page.do_merge(banks[0], banks[1])
        self.assertIn("Accounts merged", page.notice.text())
        self.assertNotIn(banks[0], services.read_accounts(self.ws)["names"])

    def test_card_file_warning_ticks_reverse_and_shows_the_effect(self):
        from decimal import Decimal
        from aera.bank_file_import import Preview
        dialog = BankFilePreviewDialog(Preview("csv", 1.0, ("Date",), (("2026-01-01",),), 1), "Card",
                                       advice={"reversed": True, "remembered": None}, first_amount=Decimal("54.20"))
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.reverse.isChecked())
        self.assertIn("-54.20: money out", dialog.example.text())
        dialog.reverse.setChecked(False)
        self.assertIn("54.20: money in", dialog.example.text())


if __name__ == "__main__":
    unittest.main()
