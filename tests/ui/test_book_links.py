"""Worksheet screens read from and post to the books."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import security
from aera.storage import CompanyStore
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


class LoadFromBooksTests(unittest.TestCase):
    setUp, count = BookLinkTests.setUp, BookLinkTests.count

    def grid(self, page, name):
        table = page.grids[name]
        return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]

    def test_funds_take_tagged_income_and_expense_and_owners_from_invoices(self):
        book_links.post_once(self.ws, "f1", "2026-05-01", "Dues [Fund: OP]", "Operating bank", "Sales", D("90.00"))
        book_links.post_once(self.ws, "f2", "2026-05-02", "Repair [Fund: OP]", "Operating expenses", "Operating bank", D("30.00"))
        customer = next(p for p in services.list_parties(self.ws) if p["kind"] == "customer")
        document = services.create_document(self.ws, "AR", customer["id"], "500.00", "2026-05-03")
        page = worksheets.PAGES["funds"](self.window)
        page.load_from_books()
        self.assertIn(["OP", "60.00"], self.grid(page, "lines"), page.notice.text())
        self.assertIn([customer["name"], "assessment", "2026-05-03", "500.00", document], self.grid(page, "owners"))

    def test_forecast_history_comes_from_invoices_and_bills(self):
        page = worksheets.PAGES["forecasts"](self.window)
        page.load_from_books()
        rows = self.grid(page, "history")
        self.assertTrue(rows, page.notice.text())
        documents = services.list_documents(self.ws)
        self.assertEqual(sum(D(r[2]) for r in rows), sum(D(str(d["total"])) for d in documents))

    def test_group_balances_come_from_company_files_but_not_protected_ones(self):
        other = self.ws.path.parent / "Second.aera"
        sample_company.create(other, ControlledLedgerEngine())
        page = worksheets.PAGES["group"](self.window)
        page.load_from_books(f"{self.ws.path.stem}, Second")
        rows = self.grid(page, "balances")
        self.assertEqual({r[0] for r in rows}, {self.ws.path.stem, "Second"}, page.notice.text())
        for company in (self.ws.path.stem, "Second"):
            self.assertEqual(sum(D(r[2]) for r in rows if r[0] == company), D("0"))
        security.create_user(CompanyStore(other), "owner", "synthetic-owner-pass", role="admin")
        for bad in ("Second", "../Second", "Nowhere"):
            with self.assertRaises(ValueError, msg=bad):
                book_links.company_balances(self.ws, [bad])

    def test_accruals_show_what_is_posted(self):
        page = worksheets.PAGES["accruals"](self.window)
        page.post_month("2026-03")
        page.calculate()
        rows = [[page.results.item(r, c).text() for c in range(4)] for r in range(page.results.rowCount())]
        self.assertEqual([r[3] for r in rows if r[1] == "2026-03"], ["posted"])
        self.assertEqual([r[2] for r in rows if r[0].startswith("Tie-out")], ["1100.00"])
