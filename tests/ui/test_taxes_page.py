import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel

from aera.ui import services
from aera.ui.shell import MainWindow
from aera.ui.taxes_page import BANNER, RETURNS_BANNER, TaxesPage
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


def _all_text(page):
    return "\n".join(label.text() for label in page.findChildren(QLabel))


class TaxesPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.win.open_page("taxes")
        self.page = self.win.tabs.currentWidget()

    def test_page_is_labelled_estimate_not_for_filing_with_sign_convention(self):
        self.assertIsInstance(self.page, TaxesPage)
        text = _all_text(self.page)
        self.assertIn("ESTIMATE, NOT FOR FILING", BANNER)
        self.assertIn("ESTIMATE, NOT FOR FILING", text)
        self.assertIn("positive employer tax cost", text)
        self.assertEqual(self.page.table.rowCount(), 0)

    def test_estimate_lists_each_employer_line_from_the_draft_table(self):
        self.page.wages.setText("50000, 200000")
        self.page.estimate()
        labels = [self.page.table.item(r, 0).text() for r in range(self.page.table.rowCount())]
        self.assertEqual(len(labels), 3)
        self.assertTrue(all(label.startswith("estimate, not for filing") for label in labels))
        self.assertIn("draft, not verified for filing", self.page.notice.text())

    def test_bad_wage_is_refused_with_the_reason(self):
        self.page.wages.setText("fifty thousand")
        self.page.estimate()
        self.assertIn("not a number", self.page.notice.text())
        self.assertEqual(self.page.table.rowCount(), 0)

    def test_year_without_a_draft_table_gives_no_estimate(self):
        self.page.year.setText("1999")
        self.page.wages.setText("1000")
        self.page.estimate()
        self.assertIn("No estimate", self.page.notice.text())
        self.assertEqual(self.page.table.rowCount(), 0)


class UnemploymentReturnPageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder
        self.engine = ControlledLedgerEngine()
        self.win = MainWindow(Path(folder.name) / "config", engine=self.engine)
        self.addCleanup(self.win.close)
        self.ws = self.win.workspace = services.create_company(
            Path(folder.name) / "Returns.aera", "Return Co", self.engine)
        self.win.open_page("taxes")
        self.page = self.win.tabs.currentWidget()

    def _row(self, employee_id, name, state, salary, rate, **extra):
        row = {"employee_id": employee_id, "name": name, "state": state, "filing_status": "single",
               "pay_periods": "12", "salary": salary, "step2": "no", "step3": "0", "step4a": "0",
               "step4b": "0", "step4c": "0", "suta_rate": rate}
        row.update(extra)
        return row

    def _add_run(self, run_id, day, rows, approve=True):
        services.create_pay_run(self.ws, run_id, day, "Preparer", rows)
        if approve:
            services.approve_pay_run(self.ws, run_id, "Approver")

    def test_page_shows_return_banner_and_enables_training_only_for_mississippi(self):
        text = _all_text(self.page)
        self.assertIn("STATE UNEMPLOYMENT RETURN WORKSHEETS - NOT AN E-FILE", text)
        self.assertTrue(RETURNS_BANNER.startswith("STATE UNEMPLOYMENT RETURN WORKSHEETS"))
        self.assertEqual(self.page.returns_state.currentData(), "TX")
        self.assertFalse(self.page.returns_training.isEnabled())
        self.page.returns_state.setCurrentIndex(self.page.returns_state.findData("MS"))
        self.assertTrue(self.page.returns_training.isEnabled())

    def test_tx_return_builds_only_approved_runs_and_saves_pdf(self):
        self._add_run("T-DRAFT", "2026-02-10", [self._row("T2", "Draft Person", "TX", "5000", "2.7")],
                      approve=False)
        self._add_run("T-APP", "2026-02-20", [self._row("T1", "Synthetic Texas", "TX", "4000", "2.7")])
        page = self.page
        page.returns_state.setCurrentIndex(page.returns_state.findData("TX"))
        page.returns_quarter.setCurrentIndex(page.returns_quarter.findData(1))
        page.returns_year.setText("2026")
        page.returns_rate.setText("2.7")
        result = page.build_return()
        self.assertIsNotNone(result)
        self.assertEqual(result.total_wages, D("4000"))
        rows = {page.returns_table.item(r, 0).text(): page.returns_table.item(r, 1).text()
                for r in range(page.returns_table.rowCount())}
        self.assertEqual(rows["Item 7 - Quarterly report period"], "12026")
        self.assertEqual(rows["Item 13 - Total (gross) wages paid this quarter"], "$4,000.00")
        self.assertEqual(rows["Item 14 - Taxable wages paid this quarter"], "$4,000.00")
        self.assertEqual(rows["Item 15 - Tax due (Item 14 x Item 4)"], "$108.00")
        self.assertEqual(rows["Reconciled with payroll SUTA"], "Yes")
        self.assertEqual(page.returns_employees.rowCount(), 1)
        self.assertEqual(page.returns_employees.item(0, 1).text(), "Synthetic Texas")
        self.assertEqual(page.returns_employees.item(0, 4).text(), "4,000.00")
        self.assertIn("TWC-C-3 2026 Q1 worksheet. Total due $108.00.", page.returns_notice.text())
        self.assertIn("Reconciles with payroll SUTA.", page.returns_notice.text())
        self.assertIn("Not an e-file.", page.returns_notice.text())
        out = Path(self.folder.name) / "tx-c3.pdf"
        self.assertTrue(page.save_return_to(out))
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved", page.returns_notice.text())

    def test_ms_return_needs_training_rate_and_shows_ui2_items(self):
        self._add_run("M-APP", "2026-05-15", [self._row("M1", "Synthetic Miss", "MS", "5000", "1.0")])
        page = self.page
        page.returns_state.setCurrentIndex(page.returns_state.findData("MS"))
        page.returns_quarter.setCurrentIndex(page.returns_quarter.findData(2))
        page.returns_rate.setText("1.0")
        page.returns_training.setText("")
        self.assertIsNone(page.build_return())
        self.assertIn("training contribution rate", page.returns_notice.text())
        self.assertEqual(page.returns_table.rowCount(), 0)
        page.returns_training.setText("0.20")
        result = page.build_return()
        self.assertIsNotNone(result)
        self.assertEqual(result.total_taxable_wages, D("5000"))
        self.assertEqual(result.ui_contribution, D("50.00"))
        self.assertEqual(result.training_contribution, D("10.00"))
        self.assertEqual(result.total_due, D("60.00"))
        rows = {page.returns_table.item(r, 0).text(): page.returns_table.item(r, 1).text()
                for r in range(page.returns_table.rowCount())}
        self.assertEqual(rows["Item 8 - UI contributions due (Item 7 x UI rate)"], "$50.00")
        self.assertEqual(rows["Item 9 - Training contributions due (Item 7 x training rate)"], "$10.00")
        self.assertEqual(rows["Item 10 - Total contributions due (Items 8 plus 9)"], "$60.00")
        self.assertEqual(rows["Reconciled with payroll UI contributions"], "Yes")
        self.assertEqual(page.returns_employees.item(0, 1).text(), "Synthetic Miss")
        self.assertIn("MDES-UI-2-UI-3 2026 Q2 worksheet. Total due $60.00.", page.returns_notice.text())

    def test_refusals_show_reason_and_leave_tables_empty(self):
        page = self.page
        page.returns_rate.setText("2.7")
        self.assertIsNone(page.build_return())
        self.assertIn("No approved Texas pay runs", page.returns_notice.text())
        self._add_run("A", "2026-02-20", [self._row("T1", "Synthetic Texas", "TX", "4000", "2.7")])
        page.returns_year.setText("twenty")
        self.assertIsNone(page.build_return())
        self.assertIn("whole number", page.returns_notice.text())
        self.assertEqual(page.returns_table.rowCount(), 0)
        self.assertEqual(page.returns_employees.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
