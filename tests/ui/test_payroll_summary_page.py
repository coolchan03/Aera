import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.company import CompanyService
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, run_payroll
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.payroll_summary_page import PayrollSummaryPage
from aera.ui.shell import MainWindow
from aera.ui.demo import DemoEngine

APP = QApplication.instance() or QApplication([])
PERIODS = 26
W4 = W4Inputs(step2_box=False, step3=D("0"), step4a=D("0"), step4b=D("0"), step4c=D("0"))


def emp(**changes):
    base = dict(employee_id="E-1", name="Synthetic Employee", state="TX", filing_status="single",
                pay_periods=PERIODS, regular_hours=None, overtime_hours=D("0"), hourly_rate=None,
                salary=D("2000.00"), overtime_threshold=D("40"), overtime_multiplier=D("1.5"),
                w4=W4, pretax=(), posttax=(), prior_ss=D("0"), prior_medicare=D("0"), prior_futa=D("0"))
    base.update(changes)
    return EmployeeInput(**base)


class PayrollSummaryPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.path = Path(self.folder.name) / "payroll-summary.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Payroll")
        save_pay_run(CompanyStore(self.path), run_payroll("RUN-1", date(2026, 2, 15), [emp()], "Preparer A",
                                                          2026, StateRules()))

    def _open(self):
        workspace = services.open_company(self.path, None)
        self.win._open(workspace)
        return PayrollSummaryPage(self.win)

    def test_no_company_message_and_refusal(self):
        page = PayrollSummaryPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_run("2026"))
        self.assertIn("No company is open", page.notice.text())
        self.assertFalse(page.do_export(Path(self.folder.name) / "x.csv"))

    def test_run_summary_fills_rows_and_totals(self):
        page = self._open()
        page.year.setText("2026")
        summary = page.do_run()
        self.assertIsNotNone(summary)
        self.assertEqual(page.table.rowCount(), 4)
        self.assertEqual(page.table.item(0, 0).text(), "Q1")
        self.assertEqual(page.table.item(0, 1).text(), "1")
        self.assertEqual(page.table.item(0, 2).text(), "1")
        self.assertEqual(page.table.item(0, 3).text(), "2000.00")
        self.assertEqual(page.table.item(0, 4).text(), "156.15")
        self.assertEqual(page.table.item(0, 5).text(), "248.00")  # Social Security employee + employer
        self.assertEqual(page.table.item(0, 6).text(), "58.00")   # Medicare employee + employer
        self.assertEqual(page.table.item(0, 9).text(), "1690.85")
        self.assertEqual(page.table.item(1, 1).text(), "0")
        self.assertIn("Year total: 1 run(s), 1 employee(s)", page.totals.text())
        self.assertIn("No tax rules were applied", page.notice.text())

    def test_empty_year_and_bad_year(self):
        page = self._open()
        self.assertIsNotNone(page.do_run("2025"))
        self.assertEqual(page.table.rowCount(), 4)
        self.assertIn("No pay runs are saved for 2025", page.totals.text())
        self.assertIsNone(page.do_run("not-a-year"))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Year must be", page.notice.text())

    def test_export_csv(self):
        page = self._open()
        target = Path(self.folder.name) / "summary.csv"
        self.assertFalse(page.do_export(target))  # run first
        page.do_run("2026")
        self.assertTrue(page.do_export(target))
        text = target.read_text(encoding="utf-8")
        self.assertIn("Quarter,Runs,Employees,Gross", text)
        self.assertIn("Q1,1,1,2000.00,156.15,", text)
        self.assertIn("TOTAL,1,1,2000.00,156.15,", text)
        self.assertIn("Exported the payroll summary", page.notice.text())


if __name__ == "__main__":
    unittest.main()
