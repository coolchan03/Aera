"""Saved employees, check printing, report drill-down, schedules, forecasts and workpaper notes."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui import sample_company, services, worksheets
from aera.ui.checks_page import ChecksPage
from aera.ui.employees_page import EmployeesPage, saved_pay_rows
from aera.ui.reports_page import ReportsPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window = MainWindow(self.folder / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.window.workspace = sample_company.create(self.folder / "T.aera", ControlledLedgerEngine())


class EmployeeTests(Base):
    def test_saved_employees_fill_a_pay_run_with_wages_already_paid(self):
        rows = saved_pay_rows(self.window.workspace, "2026-12-04")
        self.assertEqual((rows[0]["employee_id"], D(rows[0]["prior_wages"])), ("E-1", D("2000.00")))
        run = services.create_pay_run(self.window.workspace, "RUN-9", "2026-12-04", "preparer", rows)
        self.assertEqual(run.results[0].gross, D("2000.00"))

    def test_employees_are_edited_and_saved(self):
        page = EmployeesPage(self.window)
        page.add("employees", ["E-2", "Second", "IL"])
        self.assertTrue(page.save(), page.notice.text())
        self.assertEqual(EmployeesPage(self.window).grids["employees"].rowCount(), 2)
        page.add("employees", ["E-2", "Duplicate", "IL"])
        self.assertFalse(page.save())


class CheckTests(Base):
    def test_a_check_is_numbered_printed_and_voided(self):
        page = ChecksPage(self.window)
        before = page.table.rowCount()
        page.payee.setText("Test Payee")
        page.amount.setText("1234.56")
        target = self.folder / "check.pdf"
        self.assertTrue(page.print_check(target), page.notice.text())
        data = target.read_bytes()
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertIn(b"Test Payee", data)
        self.assertIn(b"One thousand two hundred thirty-four and 56/100", data)
        self.assertEqual(ChecksPage(self.window).table.rowCount(), before + 1)
        page.table.selectRow(before)
        page.void_selected("printed in error")
        self.assertEqual(ChecksPage(self.window).table.item(before, 4).text(), "void")

    def test_bad_input_uses_no_check_number(self):
        page = ChecksPage(self.window)
        before = page.table.rowCount()
        page.payee.setText("x")
        page.amount.setText("-1")
        self.assertFalse(page.print_check(self.folder / "no.pdf"))
        self.assertEqual(ChecksPage(self.window).table.rowCount(), before)


class DrillDownTests(Base):
    def test_double_clicking_an_account_line_opens_its_ledger(self):
        page = ReportsPage(self.window)
        page.kind.setCurrentIndex(page.kind.findData("trial_balance"))
        page.run()
        name = page.table.item(0, 0).text()
        page.drill(0)
        self.assertEqual(page.kind.currentData(), "general_ledger", name)
        self.assertEqual(page.account.currentText().strip().split(" ")[-1], name.split(" ")[-1])


class MoreWorksheetTests(Base):
    def test_schedules_forecasts_and_notes_work_out(self):
        for key, wanted in (("accruals", "100.00"), ("forecasts", "600.00"), ("workpapers", "1")):
            page = worksheets.PAGES[key](self.window)
            page.calculate()
            cells = [page.results.item(r, c).text() for r in range(page.results.rowCount())
                     for c in range(page.results.columnCount())]
            self.assertIn(wanted, cells, f"{key}: {page.notice.text()} {cells}")
            self.window.open_page(key)


class PackageAndLoanTests(Base):
    def test_a_financial_package_has_a_cover_notes_and_three_statements(self):
        page = ReportsPage(self.window)
        target = self.folder / "package.html"
        self.assertTrue(page.save_package(target, "Preparer", "Unaudited test note."), page.notice.text())
        text = target.read_text(encoding="utf-8")
        for wanted in ("Aera Test Company", "Preparer", "Unaudited test note.", "Profit", "Balance", "Trial"):
            self.assertIn(wanted, text)

    def test_a_variable_rate_loan_changes_payment_at_the_reset(self):
        page = worksheets.PAGES["loanrates"](self.window)
        page.calculate()
        table = page.results
        payments = {table.item(r, 1).text(): table.item(r, 2).text() for r in range(table.rowCount())}
        self.assertEqual(table.rowCount(), 12, page.notice.text())
        self.assertNotEqual(payments["6"], payments["7"])
