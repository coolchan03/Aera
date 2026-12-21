import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class ThemeAppliedTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)

    def test_light_theme_applies_tokens_and_stylesheet(self):
        self.win.set_accent("#2b6cb0")
        self.win.set_theme("light")
        self.assertEqual(self.win.palette().color(QPalette.Window).name(), "#f5f7fb")
        self.assertEqual(self.win.palette().color(QPalette.Text).name(), "#182235")
        self.assertEqual(self.win.palette().color(QPalette.Highlight).name(), "#2b6cb0")
        self.assertEqual(APP.palette().color(QPalette.Base).name(), "#ffffff")
        self.assertEqual(APP.palette().color(QPalette.PlaceholderText).name(), "#526075")
        sheet = APP.styleSheet()
        self.assertIn("QListWidget#navigation", sheet)
        self.assertIn("QTabBar::tab:selected", sheet)
        self.assertIn("#F5F7FB", sheet)
        self.assertIn("#2B6CB0", sheet)
        self.assertNotIn("$", sheet)

    def test_dark_theme_applies_dark_tokens(self):
        self.win.set_theme("dark")
        self.assertEqual(self.win.palette().color(QPalette.Window).name(), "#0b1220")
        self.assertEqual(self.win.palette().color(QPalette.Text).name(), "#e8eef7")
        self.assertEqual(self.win.palette().color(QPalette.Highlight).name(), "#2b6cb0")
        self.assertEqual(APP.palette().color(QPalette.Base).name(), "#121c2e")
        self.assertEqual(APP.palette().color(QPalette.PlaceholderText).name(), "#aab8cc")
        sheet = APP.styleSheet()
        self.assertIn("#0B1220", sheet)
        self.assertIn("#E8EEF7", sheet)
        self.assertNotIn("$", sheet)

    def test_accent_changes_highlight_and_focus(self):
        self.win.set_theme("light")
        self.win.set_accent("#aa3300")
        self.assertEqual(self.win.palette().color(QPalette.Highlight).name(), "#aa3300")
        self.assertIn("#AA3300", APP.styleSheet())

    def test_system_theme_follows_the_operating_system_scheme(self):
        self.win.set_theme("system")
        with mock.patch.object(self.win, "_system_scheme", return_value="dark"):
            self.assertEqual(self.win.resolved_theme(), "dark")
            self.win.apply_appearance()
        self.assertEqual(self.win.palette().color(QPalette.Window).name(), "#0b1220")
        with mock.patch.object(self.win, "_system_scheme", return_value="light"):
            self.assertEqual(self.win.resolved_theme(), "light")
            self.win.apply_appearance()
        self.assertEqual(self.win.palette().color(QPalette.Window).name(), "#f5f7fb")

    def test_navigation_keeps_its_width_when_many_tabs_are_open(self):
        for key in ("dashboard", "accounts", "banking", "reports", "payroll", "budgets", "taxes"):
            self.win.open_page(key)
        self.win.resize(1280, 800)
        self.win.show()
        APP.processEvents()
        self.assertGreaterEqual(self.win.nav.width(), 232)
        self.assertEqual(self.win.nav.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)


if __name__ == "__main__":
    unittest.main()
