import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.closing_page import ClosingPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
EQUITY = "e" * 32
TYPES = {"a" * 32: "ASSET", "b" * 32: "INCOME", EQUITY: "EQUITY"}
NAMES = {"a" * 32: "DEMO bank (synthetic)", "b" * 32: "DEMO income (synthetic)",
         EQUITY: "Retained earnings (synthetic)"}


class ClosingPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.ws = services.load_demo(self.folder.name)

    def test_no_company_messages(self):
        page = ClosingPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_preview())
        self.assertFalse(page.do_export(Path(self.folder.name) / "x.csv"))

    def test_demo_without_equity_account_says_so_and_refuses(self):
        self.win._open(self.ws)
        page = ClosingPage(self.win)
        self.assertIn("No EQUITY account", page.notice.text())
        self.assertIsNone(page.do_preview(EQUITY, "2026-12-31"))
        self.assertIn("Closing preview not built", page.notice.text())

    def test_preview_and_export_with_equity_account(self):
        self.win._open(self.ws)
        with mock.patch.object(services, "company_types", return_value=(TYPES, NAMES, ["a" * 32])), \
                mock.patch.object(services, "read_accounts",
                                  return_value={"types": TYPES, "names": NAMES, "postings": [],
                                                "chart": None}):
            page = ClosingPage(self.win)
            self.assertEqual(page.retained.count(), 1)
            self.assertEqual(page.retained.currentData(), EQUITY)
            proposal = page.do_preview(entry_date="2026-12-31")
            self.assertIsNotNone(proposal)
            self.assertEqual(proposal.net_income, __import__("decimal").Decimal("165.25"))
            self.assertEqual(page.table.rowCount(), 5)  # income, equity, 3 summary rows
            texts = [page.table.item(r, 0).text() for r in range(page.table.rowCount())]
            self.assertEqual(texts[0], "DEMO income (synthetic)")
            self.assertEqual(texts[1], "Retained earnings (synthetic)")
            self.assertIn("Preview only; nothing was posted", page.notice.text())
            path = Path(self.folder.name) / "closing.csv"
            self.assertTrue(page.do_export(path))
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("Account,Amount\n"))
            self.assertIn("Net income,165.25", text)
            self.assertIn("These reports have not been audited.", text)
            # A date before the postings leaves nothing to close.
            self.assertIsNone(page.do_preview(EQUITY, "2026-01-01"))
            self.assertIn("No income or expense balances", page.notice.text())


if __name__ == "__main__":
    unittest.main()
