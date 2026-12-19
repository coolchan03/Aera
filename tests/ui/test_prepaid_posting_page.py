import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from decimal import Decimal as D

from PySide6.QtWidgets import QApplication

from aera.company import CompanyService
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.prepaid_page import PrepaidPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
STOCK = DemoEngine.BANK
INCOME = DemoEngine.INCOME


def fields(**overrides):
    base = {"description": "Synthetic insurance", "payee": "Synthetic Co", "cost": "100.00",
            "start_date": "2026-01-31", "months": "3", "expense_account_id": INCOME,
            "prepaid_account_id": STOCK, "note": ""}
    base.update(overrides)
    return base


class PrepaidPostingPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return PrepaidPage(self.win)

    def test_post_due_entries_posts_and_marks_schedule(self):
        page = self._page()
        record = page.do_add(fields())
        self.assertIsNotNone(record)
        self.assertEqual(page.post_button.text(), "Post due entries...")
        self.assertEqual(len(page.through_date.text()), 10)
        store = CompanyStore(self.win.workspace.path)
        before = len(read_postings(store))
        result = page.do_post(record["prepaid_id"], "2026-02-28")
        self.assertIsNotNone(result)
        self.assertEqual(result["posted"], 2)
        self.assertEqual(result["total"], D("66.66"))
        self.assertIn("Posted 2 entries, total 66.66", page.notice.text())
        self.assertEqual([page.schedule.item(r, 5).text() for r in range(3)], ["Posted", "Posted", ""])
        self.assertEqual(len(read_postings(store)), before + 2)
        again = page.do_post(record["prepaid_id"], "2026-02-28")
        self.assertEqual(again["posted"], 0)
        self.assertIn("No entries were due to post. 2 were already posted.", page.notice.text())
        self.assertEqual(len(read_postings(store)), before + 2)

    def test_missing_prepaid_account_shows_refusal_and_posts_nothing(self):
        page = self._page()
        record = page.do_add(fields(prepaid_account_id=""))
        store = CompanyStore(self.win.workspace.path)
        before = len(read_postings(store))
        result = page.do_post(record["prepaid_id"], "2026-12-31")
        self.assertIsNone(result)
        self.assertIn("prepaid asset account", page.notice.text())
        self.assertEqual(len(read_postings(store)), before)
        self.assertEqual([page.schedule.item(r, 5).text() for r in range(3)], ["", "", ""])

    def test_no_engine_shows_message_and_posts_nothing(self):
        self._page()
        page = PrepaidPage(self.win)
        # Save a prepaid in a company file whose workspace has no service.
        path = Path(self.folder.name) / "no_engine.aera"
        CompanyService(DemoEngine()).create(path, name="No engine synthetic")
        self.win._open(services.Workspace(path, "No engine synthetic", False, None))
        page = PrepaidPage(self.win)
        record = page.do_add(fields())
        result = page.do_post(record["prepaid_id"], "2026-12-31")
        self.assertIsNone(result)
        self.assertIn("No ledger engine is available. Nothing was posted.", page.notice.text())
        self.assertEqual(read_postings(CompanyStore(path)), [])

    def test_no_company_and_missing_selection(self):
        page = PrepaidPage(self.win)
        self.assertIsNone(page.do_post("missing", "2026-12-31"))
        self.assertIn("No company is open", page.notice.text())
        page._on_post()
        self.assertIn("No company is open", page.notice.text())

    def test_edit_and_remove_refused_after_posting(self):
        page = self._page()
        record = page.do_add(fields())
        page.do_post(record["prepaid_id"], "2026-01-31")
        self.assertIsNone(page.do_update(record["prepaid_id"], fields(cost="200.00")))
        self.assertIn("posted entries", page.notice.text())
        self.assertFalse(page.do_remove(record["prepaid_id"]))
        self.assertIn("posted entries", page.notice.text())
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 4).text(), "100.00")


if __name__ == "__main__":
    unittest.main()
