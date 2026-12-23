import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.register import RegisterPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class RegisterWidthTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = MainWindow(Path(folder.name) / "config")
        self.addCleanup(self.window.close)
        self.window.workspace = services.load_demo(folder.name)

    def test_a_resized_column_keeps_its_width_and_others_still_fit_their_text(self):
        page = RegisterPage(self.window)
        page.table.horizontalHeader().resizeSection(3, 333)
        self.assertEqual(self.window.settings.register_widths, ("Transfer=333",))
        again = RegisterPage(self.window)
        self.assertEqual(again.table.columnWidth(3), 333)
        self.assertGreater(again.table.columnWidth(0), 30)

    def test_damaged_width_entries_are_ignored(self):
        from dataclasses import replace
        self.window.apply_settings(replace(self.window.settings, register_widths=("Transfer=abc", "Gone=10")))
        self.assertGreater(RegisterPage(self.window).table.columnWidth(3), 30)
