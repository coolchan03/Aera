import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from datetime import date
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.storage import CompanyStore
from aera.ui.period_lock_page import PeriodLockPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class PeriodLockPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return PeriodLockPage(self.win)

    def test_no_company_message(self):
        page = PeriodLockPage(self.win)
        self.assertIn("No company is open", page.current.text())
        self.assertFalse(page.do_lock("2026-01-31", "tester", True))
        self.assertIn("No company is open", page.notice.text())

    def test_lock_advances_and_shows_date(self):
        page = self._page()
        self.assertIn("No lock date set", page.current.text())
        self.assertTrue(page.do_lock("2026-01-31", "synthetic tester", True))
        self.assertIn("Locked through 2026-01-31", page.current.text())
        self.assertIn("Locked through 2026-01-31", page.notice.text())
        snapshot = CompanyStore(self.win.workspace.path).read()
        self.assertEqual(snapshot.closed_through, date(2026, 1, 31))
        # moving forward again works; the same date is refused
        self.assertFalse(page.do_lock("2026-01-31", "synthetic tester", True))
        self.assertIn("already locked", page.notice.text())
        self.assertTrue(page.do_lock("2026-02-28", "synthetic tester", True))
        self.assertEqual(CompanyStore(self.win.workspace.path).read().closed_through, date(2026, 2, 28))

    def test_refusals_save_nothing(self):
        page = self._page()
        store = CompanyStore(self.win.workspace.path)
        before = store.read().generation
        self.assertFalse(page.do_lock("2026-01-31", "tester", False))
        self.assertIn("confirmation", page.notice.text())
        self.assertFalse(page.do_lock("2026-01-31", "  ", True))
        self.assertIn("who is locking", page.notice.text())
        self.assertFalse(page.do_lock("31-01-2026", "tester", True))
        self.assertIn("YYYY-MM-DD", page.notice.text())
        self.assertEqual(store.read().generation, before)
        self.assertTrue(page.do_lock("2026-03-31", "tester", True))
        generation = store.read().generation
        self.assertFalse(page.do_lock("2026-02-01", "tester", True))
        self.assertIn("cannot move backward", page.notice.text())
        self.assertEqual(store.read().generation, generation)
        self.assertEqual(store.read().closed_through, date(2026, 3, 31))


if __name__ == "__main__":
    unittest.main()
