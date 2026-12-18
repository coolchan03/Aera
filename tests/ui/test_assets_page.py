import os
import re
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel

from aera.ui.assets_page import AssetsLoansPage, STATUS
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class AssetsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_page_says_not_built_with_reasons_and_shows_no_figures(self):
        self.win.load_demo_company()
        self.win.open_page("assets")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, AssetsLoansPage)
        self.assertEqual(page.status.text(), STATUS)
        texts = [re.sub(r"<[^>]+>", "", label.text()) for label in page.findChildren(QLabel)]
        self.assertIn("Not built yet", "\n".join(texts))
        self.assertFalse(any(ch.isdigit() for t in texts for ch in t))


if __name__ == "__main__":
    unittest.main()
