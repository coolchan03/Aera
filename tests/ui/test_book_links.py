"""Worksheet screens read from and post to the books."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import book_links, sample_company, services, worksheets
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class BookLinkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = MainWindow(Path(folder.name) / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.ws = self.window.workspace = sample_company.create(Path(folder.name) / "T.aera",
                                                                ControlledLedgerEngine())

    def count(self):
        return len(services.read_accounts(self.ws)["postings"])

    def test_an_accrual_month_posts_once(self):
        page = worksheets.PAGES["accruals"](self.window)
        before, start = self.count(), book_links.balance(self.ws, "Operating expenses")
        page.post_month("2026-03")
        self.assertEqual(self.count(), before + 1, page.notice.text())
        self.assertEqual(book_links.balance(self.ws, "Operating expenses") - start, D("100.00"))
        page.post_month("2026-03")
        self.assertIn("already posted", page.notice.text())
        self.assertEqual(self.count(), before + 1)

    def test_job_costs_come_from_tagged_entries(self):
        book_links.post_once(self.ws, "k1", "2026-05-01", "Lumber [Job: Deck]", "Operating expenses",
                             "Operating bank", D("40.00"))
        page = worksheets.PAGES["jobs"](self.window)
        page.load_from_books()
        rows = [[page.grids["costs"].item(r, c).text() for c in range(3)]
                for r in range(page.grids["costs"].rowCount())]
        self.assertIn(["Deck", "Operating expenses", "40.00"], rows, page.notice.text())
        page.load_from_books()
        self.assertEqual(page.grids["costs"].rowCount(), len(rows))

    def test_a_fund_tied_to_an_account_shows_its_balance(self):
        page = worksheets.PAGES["funds"](self.window)
        page.grids["funds"].item(0, 3).setText("Operating bank")
        page.grids["lines"].setRowCount(0)
        page.grids["reserves"].setRowCount(0)
        page.calculate()
        self.assertEqual(D(page.results.item(0, 1).text()), book_links.balance(self.ws, "Operating bank"),
                         page.notice.text())

    def test_mileage_reimbursement_posts_once(self):
        page = worksheets.PAGES["mileage"](self.window)
        before = self.count()
        page.post_reimbursement("Operating expenses", "Operating bank", "2026-12-20")
        self.assertEqual(self.count(), before + 1, page.notice.text())
        page.post_reimbursement("Operating expenses", "Operating bank", "2026-12-20")
        self.assertEqual(self.count(), before + 1)
