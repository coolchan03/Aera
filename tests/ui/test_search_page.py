import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.search_page import SearchPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class SearchPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return SearchPage(self.win)

    def test_no_company_message(self):
        page = SearchPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertEqual(page.do_search("synthetic"), [])
        self.assertIn("No company is open", page.notice.text())

    def test_search_finds_saved_party_and_shows_row(self):
        page = self._page()
        services.save_party(self.win.workspace, {"kind": "customer", "name": "Synthetic Search Customer",
                                                 "address": "", "email": "search@example.test", "phone": "",
                                                 "default_terms": ""})
        rows = page.do_search("search customer")
        self.assertTrue(rows)
        self.assertEqual(rows[0]["kind"], "Party")
        self.assertEqual(rows[0]["title"], "Synthetic Search Customer")
        self.assertEqual(page.table.rowCount(), len(rows))
        self.assertEqual(page.table.item(0, 0).text(), "Party")
        self.assertIn("result(s) found", page.notice.text())
        self.assertIn("Nothing was changed", page.notice.text())

    def test_empty_query_shows_refusal_and_clears_table(self):
        page = self._page()
        page.do_search("synthetic")
        self.assertGreater(page.table.rowCount(), 0)
        rows = page.do_search("   ")
        self.assertEqual(rows, [])
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Type something to search for", page.notice.text())

    def test_no_match_notice(self):
        page = self._page()
        rows = page.do_search("zzz-no-such-synthetic-text-zzz")
        self.assertEqual(rows, [])
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("No matches found", page.notice.text())

    def test_refresh_clears_results(self):
        page = self._page()
        services.save_party(self.win.workspace, {"kind": "vendor", "name": "Synthetic Refresh Vendor",
                                                 "address": "", "email": "", "phone": "", "default_terms": ""})
        page.do_search("refresh vendor")
        self.assertEqual(page.table.rowCount(), 1)
        page.refresh()
        self.assertEqual(page.table.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
