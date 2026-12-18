import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel

from aera.company import CompanyService
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow, DashboardPage

APP = QApplication.instance() or QApplication([])


def _text(page):
    return "\n".join(label.text() for label in page.findChildren(QLabel))


class DashboardPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name))
        self.addCleanup(self.win.close)

    def test_no_company_shows_no_data_message(self):
        self.win.open_page("dashboard")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, DashboardPage)
        self.assertIn("No company is open", _text(page))
        self.assertNotIn("0.00", _text(page))

    def test_demo_company_shows_figures_from_saved_postings(self):
        self.win.load_demo_company()
        self.win.open_page("dashboard")
        text = _text(self.win.tabs.currentWidget())
        self.assertIn("165.25", text)  # 125.25 + 40.00 synthetic receipts
        self.assertIn("DEMO", text)

    def test_company_without_postings_says_no_data(self):
        path = Path(self.folder.name) / "empty.aera"
        CompanyService(DemoEngine()).create(path, name="Empty")
        self.win._open(services.open_company(path, None))
        self.win.open_page("dashboard")
        text = _text(self.win.tabs.currentWidget())
        self.assertIn("No data", text)


class ServiceTests(unittest.TestCase):
    def test_read_dashboard_none_without_workspace(self):
        self.assertIsNone(services.read_dashboard(None))


if __name__ == "__main__":
    unittest.main()
