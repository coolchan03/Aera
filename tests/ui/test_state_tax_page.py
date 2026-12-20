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
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow
from aera.ui.state_tax_page import StateTaxPage

APP = QApplication.instance() or QApplication([])
W4 = W4Inputs(step2_box=False, step3=D("0"), step4a=D("0"), step4b=D("0"), step4c=D("0"))
INFO = {"state": "TX", "agency": "Synthetic State Comptroller", "pay_url": "https://example.invalid/pay",
        "phone": "555-0100", "account_ref": "ACCT-1", "notes": "Typed by the owner",
        "source": "Synthetic test fixture"}


def emp(employee_id="E-1", state="TX", salary="2000.00"):
    return EmployeeInput(employee_id=employee_id, name=f"Synthetic {employee_id}", state=state,
                         filing_status="single", pay_periods=26, regular_hours=None, overtime_hours=D("0"),
                         hourly_rate=None, salary=D(salary), overtime_threshold=D("40"),
                         overtime_multiplier=D("1.5"), w4=W4, pretax=(), posttax=(), prior_ss=D("0"),
                         prior_medicare=D("0"), prior_futa=D("0"))


class StateTaxPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.path = Path(self.folder.name) / "state-tax.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic State Tax")
        save_pay_run(CompanyStore(self.path), run_payroll("RUN-1", date(2026, 2, 15),
                                                             [emp("E-1", "TX"), emp("E-2", "FL", "1000.00")],
                                                             "Preparer A", 2026, StateRules()))

    def _open(self):
        workspace = services.open_company(self.path, None)
        self.win._open(workspace)
        return StateTaxPage(self.win)

    def test_no_company_messages(self):
        page = StateTaxPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_run("2026"))
        self.assertIsNone(page.do_save_info(INFO))
        self.assertIsNone(page.do_remove_info("TX"))
        self.assertFalse(page.do_export(Path(self.folder.name) / "x.csv"))

    def test_run_fills_rows_and_totals(self):
        page = self._open()
        page.year.setText("2026")
        report = page.do_run()
        self.assertIsNotNone(report)
        self.assertEqual(page.table.rowCount(), 2)
        self.assertEqual([page.table.item(r, 0).text() for r in range(2)], ["FL", "TX"])
        self.assertEqual(page.table.item(1, 1).text(), "Q1")
        self.assertEqual(page.table.item(1, 2).text(), "1")
        self.assertEqual(page.table.item(1, 3).text(), "2000.00")
        self.assertEqual(page.table.item(1, 4).text(), "0.00")
        self.assertIn("state income tax withheld 0.00", page.totals.text())
        self.assertIn("No payment details are saved yet for: FL, TX", page.totals.text())
        self.assertIn("no tax form", page.notice.text())

    def test_empty_year_and_bad_year(self):
        page = self._open()
        self.assertIsNotNone(page.do_run("2025"))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("No pay runs are saved for 2025", page.totals.text())
        self.assertIsNone(page.do_run("nope"))
        self.assertEqual(page.table.rowCount(), 0)
        self.assertIn("Year must be", page.notice.text())

    def test_save_pick_and_remove_payment_info(self):
        page = self._open()
        page.do_run("2026")
        saved = page.do_save_info(INFO)
        self.assertIsNotNone(saved)
        self.assertIn("Payment details saved for TX", page.notice.text())
        self.assertEqual(page.info_table.rowCount(), 1)
        self.assertEqual(page.info_table.item(0, 1).text(), "Synthetic State Comptroller")
        self.assertIn("No payment details are saved yet for: FL", page.totals.text())  # report unchanged
        report = page.do_run("2026")
        self.assertEqual(report["missing_info"], ["FL"])
        # Bad fields are refused and save nothing.
        self.assertIsNone(page.do_save_info(dict(INFO, state="TX", agency="")))
        self.assertIn("Payment details not saved", page.notice.text())
        self.assertEqual(page.info_table.rowCount(), 1)
        # Widget fields drive the save path.
        page.state.setCurrentText("FL")
        for key, value in (("agency", "FL Agency"), ("pay_url", "https://example.invalid/fl"),
                           ("phone", ""), ("account_ref", "FL-1"), ("notes", ""),
                           ("source", "Synthetic fixture")):
            page.fields[key].setText(value)
        page._on_save_info()
        self.assertEqual(page.info_table.rowCount(), 2)
        self.assertEqual(page.info_table.item(0, 0).text(), "FL")
        # Picking a saved row fills the fields.
        page._on_pick_info(1, 0)
        self.assertEqual(page.state.currentText(), "TX")
        self.assertEqual(page.fields["agency"].text(), "Synthetic State Comptroller")
        removed = page.do_remove_info("FL")
        self.assertIsNotNone(removed)
        self.assertEqual(page.info_table.rowCount(), 1)
        self.assertIsNone(page.do_remove_info("FL"))
        self.assertIn("Payment details not removed", page.notice.text())

    def test_export_csv(self):
        page = self._open()
        target = Path(self.folder.name) / "state.csv"
        self.assertFalse(page.do_export(target))
        page.do_run("2026")
        self.assertTrue(page.do_export(target))
        text = target.read_text(encoding="utf-8")
        self.assertIn("State,Quarter,Employees,Gross wages,State income tax withheld", text)
        self.assertIn("FL,Q1,1,1000.00,0.00", text)
        self.assertIn("TX,Q1,1,2000.00,0.00", text)
        self.assertIn("TOTAL,,2,3000.00,0.00", text)
        self.assertIn("Exported the state tax worksheet", page.notice.text())
        self.assertIn("State sales tax reference (researched reference; not applied to invoices)", text)
        self.assertIn("Local sales tax rates (typed by you)", text)

    def test_sales_tax_reference_shows_researched_row(self):
        page = self._open()
        self.assertEqual(page.sales_state.count(), 51)
        ref = page.show_sales_reference("TX")
        self.assertEqual(ref["rate_percent"], D("6.25"))
        self.assertEqual(page.sales_reference["agency"], "Texas Comptroller of Public Accounts")
        label = page.sales_label.text()
        self.assertIn("Texas (TX)", label)
        self.assertIn("6.25% (Statewide sales tax)", label)
        self.assertIn("Texas Comptroller of Public Accounts", label)
        self.assertIn("https://comptroller.texas.gov/taxes/sales/", label)
        self.assertIn("checked 2026-12-19", label)
        self.assertIn("not applied to invoices", label)
        ref = page.show_sales_reference("OR")
        self.assertIsNone(ref["rate_percent"])
        self.assertIn("No general statewide sales tax", page.sales_label.text())
        self.assertIsNone(page.show_sales_reference("ZZ"))
        self.assertIn("Choose a state", page.sales_label.text())

    def test_local_sales_tax_save_pick_and_remove(self):
        page = self._open()
        self.assertEqual(page.local_table.rowCount(), 0)
        line = {"state": "TX", "locality": "Austin", "rate_percent": "8.25",
                "source": "Synthetic city finance page", "notes": "Typed by owner"}
        saved = page.do_save_local(line)
        self.assertIsNotNone(saved)
        self.assertIn("Local sales tax saved for Austin, TX", page.notice.text())
        self.assertIn("not applied to invoices", page.notice.text())
        self.assertEqual(page.local_table.rowCount(), 1)
        self.assertEqual([page.local_table.item(0, c).text() for c in range(4)],
                         ["TX", "Austin", "8.25", "Synthetic city finance page"])
        # Bad fields are refused and save nothing.
        self.assertIsNone(page.do_save_local(dict(line, rate_percent="abc")))
        self.assertIn("Local sales tax not saved", page.notice.text())
        self.assertEqual(page.local_table.rowCount(), 1)
        # Widget fields drive the save path.
        page.local_state.setCurrentText("CA")
        for key, value in (("locality", "Example County"), ("rate_percent", "1.25"),
                           ("source", "Synthetic county page"), ("notes", "")):
            page.local_fields[key].setText(value)
        page._on_save_local()
        self.assertEqual(page.local_table.rowCount(), 2)
        self.assertEqual(page.local_table.item(0, 0).text(), "CA")
        # Picking a saved row fills the fields.
        page._on_pick_local(1, 0)
        self.assertEqual(page.local_state.currentText(), "TX")
        self.assertEqual(page.local_fields["locality"].text(), "Austin")
        self.assertEqual(page.local_fields["rate_percent"].text(), "8.25")
        removed = page.do_remove_local("CA", "Example County")
        self.assertIsNotNone(removed)
        self.assertEqual(page.local_table.rowCount(), 1)
        self.assertIsNone(page.do_remove_local("CA", "Example County"))
        self.assertIn("Local sales tax not removed", page.notice.text())
        # Export after a run includes the saved local line and the reference table.
        target = Path(self.folder.name) / "state-sales.csv"
        page.do_run("2026")
        self.assertTrue(page.do_export(target))
        text = target.read_text(encoding="utf-8")
        self.assertIn("TX,Austin,8.25,Synthetic city finance page", text)
        self.assertIn("State sales tax reference (researched reference; not applied to invoices)", text)

    def test_payroll_reference_shows_researched_row(self):
        page = self._open()
        self.assertEqual(page.payroll_state.count(), 51)
        ref = page.show_payroll_reference("CA")
        self.assertEqual(ref["w4_form"], "DE 4")
        self.assertEqual(ref["suta_new_rate"], D("3.4"))
        label = page.payroll_label.text()
        self.assertIn("California (CA)", label)
        self.assertIn("SUTA taxable wage base: $7,000", label)
        self.assertIn("New-employer rate: 3.4%", label)
        self.assertIn("State employee withholding form: DE 4", label)
        self.assertIn("State Disability Insurance (SDI)", label)
        self.assertIn("employee 1.3%", label)
        self.assertIn("Workers comp: Required for covered employers", label)
        self.assertIn("Checked 2026-12-20", label)
        ref = page.show_payroll_reference("WA")
        self.assertIsNone(ref["suta_new_rate"])
        self.assertIn("no single published rate", page.payroll_label.text())
        self.assertIn("WA Cares Fund", page.payroll_label.text())
        ref = page.show_payroll_reference("NY")
        self.assertEqual(ref["w4_form"], "IT-2104")
        self.assertIsNone(page.show_payroll_reference("ZZ"))
        self.assertIn("Choose a state", page.payroll_label.text())

    def test_payroll_cost_calculation_and_export(self):
        page = self._open()
        target = Path(self.folder.name) / "estimate.csv"
        self.assertFalse(page.do_export_payroll_estimate(target))
        self.assertIn("Calculate an employer cost first", page.notice.text())
        estimate = page.do_calculate_payroll(employee_id="E-1", wages="60000", state="CA",
                                             wc_rate="1.50")
        self.assertIsNotNone(estimate)
        self.assertEqual(page.payroll_table.rowCount(), 1)
        row = [page.payroll_table.item(0, c).text() for c in range(7)]
        self.assertEqual(row, ["E-1", "60000.00", "238.00", "780.00", "0.00", "900.00", "1138.00"])
        self.assertIn("employer total 1138.00", page.payroll_totals.text())
        self.assertIn("Nothing was saved or posted", page.notice.text())
        self.assertTrue(page.do_export_payroll_estimate(target))
        text = target.read_text(encoding="utf-8")
        self.assertIn("E-1,60000.00,7000.00,3.4,researched new employer rate,238.00", text)
        self.assertIn("TOTAL,60000.00,7000.00,,,238.00,780.00,0.00,900.00,1138.00", text)
        # Widget fields drive the calculation path too.
        page.payroll_state.setCurrentIndex(page.payroll_state.findData("TX"))
        page.payroll_employee.setText("E-2")
        page.payroll_wages.setText("30000")
        page.payroll_wc_rate.setText("")
        page.do_calculate_payroll()
        self.assertEqual(page.payroll_table.item(0, 0).text(), "E-2")
        self.assertEqual(page.payroll_table.item(0, 2).text(), "243.00")
        self.assertIn("Workers' compensation is not included", page.payroll_totals.text())
        # WA without a typed SUTA rate is refused with the reason.
        page.payroll_state.setCurrentIndex(page.payroll_state.findData("WA"))
        self.assertIsNone(page.do_calculate_payroll())
        self.assertIn("Not calculated", page.notice.text())
        self.assertEqual(page.payroll_table.rowCount(), 0)
        # The full reference exports to CSV.
        ref_target = Path(self.folder.name) / "reference.csv"
        self.assertTrue(page.do_export_payroll_reference(ref_target))
        ref_text = ref_target.read_text(encoding="utf-8")
        self.assertIn("State,Name,SUTA wage base 2026", ref_text)
        self.assertIn("TX,Texas,9000,2.7", ref_text)
        self.assertEqual(len(ref_text.strip().splitlines()), 52)


if __name__ == "__main__":
    unittest.main()
