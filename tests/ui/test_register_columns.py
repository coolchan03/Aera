import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.register import ColumnDialog, RegisterPage
from aera.ui.settings import Settings, SettingsError, load_settings, save_settings
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
DEFAULT = ["Date", "No.", "Description", "Transfer", "Deposit", "Withdrawal", "Balance"]


def shown(page):
    """Visible column titles, left to right."""
    header = page.table.horizontalHeader()
    logical = [header.logicalIndex(v) for v in range(header.count())]
    return [page.table.horizontalHeaderItem(i).text() for i in logical if not page.table.isColumnHidden(i)]


class SettingsColumnTests(unittest.TestCase):
    def test_layout_round_trips_through_the_settings_file(self):
        with tempfile.TemporaryDirectory() as folder:
            save_settings(folder, Settings(register_order=("Balance", "Date"), register_hidden=("No.",)))
            loaded = load_settings(folder)
        self.assertEqual(loaded.register_order, ("Balance", "Date"))
        self.assertEqual(loaded.register_hidden, ("No.",))

    def test_layout_must_be_lists_of_column_names(self):
        for bad in ({"register_order": "Date"}, {"register_hidden": (1,)}):
            with self.assertRaises(SettingsError):
                Settings(**bad)


class RegisterColumnTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.window = MainWindow(self.config)
        self.addCleanup(self.window.close)
        self.window.workspace = services.load_demo(self.folder.name)

    def page(self):
        return RegisterPage(self.window)

    def test_default_layout_shows_every_column(self):
        self.assertEqual(shown(self.page()), DEFAULT)

    def test_chooser_hides_and_reorders_and_the_choice_is_saved(self):
        page = self.page()
        dialog = ColumnDialog(page.column_layout(), page)
        dialog.set_visible("No.", False)
        dialog.move("Balance", -4)
        page.apply_column_choice(*dialog.choice())
        expected = ["Date", "Balance", "Description", "Transfer", "Deposit", "Withdrawal"]
        self.assertEqual(shown(page), expected)
        self.assertEqual(shown(self.page()), expected)
        self.assertEqual(load_settings(self.config).register_hidden, ("No.",))

    def test_dragging_a_header_is_saved(self):
        page = self.page()
        page.table.horizontalHeader().moveSection(6, 0)
        self.assertEqual(shown(self.page())[0], "Balance")

    def test_date_description_and_amounts_cannot_be_hidden(self):
        page = self.page()
        dialog = ColumnDialog(page.column_layout(), page)
        for name in ("Date", "Description", "Deposit", "Withdrawal"):
            dialog.set_visible(name, False)
        self.assertEqual(dialog.choice()[1], ())
        self.window.apply_settings(Settings(register_hidden=("Date", "Deposit", "Transfer")))
        self.assertEqual(shown(self.page()),
                         ["Date", "No.", "Description", "Deposit", "Withdrawal", "Balance"])

    def test_unknown_and_missing_names_in_saved_layout_are_tolerated(self):
        self.window.apply_settings(Settings(register_order=("Gone", "Balance", "Balance")))
        self.assertEqual(shown(self.page()), ["Balance"] + DEFAULT[:-1])

    def test_dialog_reset_restores_the_default(self):
        self.window.apply_settings(Settings(register_order=("Balance",), register_hidden=("No.",)))
        page = self.page()
        dialog = ColumnDialog(page.column_layout(), page)
        dialog.reset()
        page.apply_column_choice(*dialog.choice())
        self.assertEqual(shown(page), DEFAULT)

    def test_amount_headers_are_right_aligned(self):
        item = self.page().table.horizontalHeaderItem(4)
        self.assertTrue(item.textAlignment() & int(Qt.AlignRight))
