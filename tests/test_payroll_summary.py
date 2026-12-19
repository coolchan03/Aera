"""Payroll summary report: quarterly totals from saved pay runs only. Synthetic fixtures."""
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from aera.company import CompanyService
from aera.company_records import update_group
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_summary import (PayrollSummaryError, quarter_of, saved_runs, summary_csv,
                                  yearly_summary)
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, run_payroll
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

PERIODS = 26
W4 = W4Inputs(step2_box=False, step3=D("0"), step4a=D("0"), step4b=D("0"), step4c=D("0"))


def emp(**changes):
    base = dict(employee_id="E-1", name="Synthetic Employee", state="TX", filing_status="single",
                pay_periods=PERIODS, regular_hours=None, overtime_hours=D("0"), hourly_rate=None,
                salary=D("2000.00"), overtime_threshold=D("40"), overtime_multiplier=D("1.5"),
                w4=W4, pretax=(), posttax=(), prior_ss=D("0"), prior_medicare=D("0"), prior_futa=D("0"))
    base.update(changes)
    return EmployeeInput(**base)


def _run(run_id, pay_date, employees, year=None):
    return run_payroll(run_id, pay_date, employees, "Preparer A", year or pay_date.year, StateRules())


class PayrollSummaryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Payroll Summary")
        self.store = CompanyStore(self.path)

    def _save(self, *runs):
        for run in runs:
            save_pay_run(self.store, run)

    def test_quarter_of(self):
        self.assertEqual([quarter_of(d) for d in ("2026-01-01", "2026-03-31", "2026-04-01", "2026-06-30",
                                                   "2026-07-01", "2026-09-30", "2026-10-01", "2026-12-31")],
                         ["Q1", "Q1", "Q2", "Q2", "Q3", "Q3", "Q4", "Q4"])
        with self.assertRaises(PayrollSummaryError):
            quarter_of("31-01-2026")

    def test_empty_company_and_empty_year(self):
        summary = yearly_summary(self.store, 2026)
        self.assertEqual(summary["year"], 2026)
        self.assertEqual([row["quarter"] for row in summary["rows"]], ["Q1", "Q2", "Q3", "Q4"])
        self.assertTrue(all(row["run_count"] == 0 and row["gross"] == D("0.00") for row in summary["rows"]))
        self.assertEqual(summary["totals"]["run_count"], 0)
        self.assertEqual(summary["runs"], [])
        self.assertTrue(summary["limits"])

    def test_quarter_sums_distinct_employees_and_year_filter(self):
        first = _run("RUN-1", date(2026, 2, 15), [emp()])
        second = _run("RUN-2", date(2026, 3, 1), [emp(), emp(employee_id="E-2", name="Synthetic Two",
                                                              salary=D("1000.00"))])
        third = _run("RUN-3", date(2026, 8, 15), [emp()])
        old = replace(first, run_id="RUN-OLD", pay_date=date(2025, 12, 31), year=2025)
        self._save(first, second, third, old)
        self.assertEqual(len(saved_runs(self.store)), 4)
        summary = yearly_summary(self.store, 2026)
        rows = {row["quarter"]: row for row in summary["rows"]}
        q1, q3, q2 = rows["Q1"], rows["Q3"], rows["Q2"]
        self.assertEqual((q1["run_count"], q1["employee_count"]), (2, 2))  # E-1 counted once
        self.assertEqual((q2["run_count"], q2["employee_count"], q2["gross"]), (0, 0, D("0.00")))
        self.assertEqual((q3["run_count"], q3["employee_count"]), (1, 1))
        r1, r2 = first.results[0], second.results
        expected_gross = r1.gross + r2[0].gross + r2[1].gross
        self.assertEqual(q1["gross"], expected_gross.quantize(D("0.01")))
        self.assertEqual(q1["gross"], D("5000.00"))
        self.assertEqual(q1["net_pay"], (r1.net_pay + r2[0].net_pay + r2[1].net_pay).quantize(D("0.01")))
        self.assertEqual(q1["income_tax"], (r1.income_tax + r2[0].income_tax + r2[1].income_tax).quantize(D("0.01")))
        self.assertEqual(q1["ss_employee"], (r1.ss_employee + r2[0].ss_employee + r2[1].ss_employee).quantize(D("0.01")))
        self.assertEqual(q1["futa_employer"], (r1.futa_employer + r2[0].futa_employer + r2[1].futa_employer).quantize(D("0.01")))
        totals = summary["totals"]
        self.assertEqual((totals["run_count"], totals["employee_count"]), (3, 2))
        self.assertEqual(totals["gross"], D("7000.00"))
        self.assertEqual(totals["ss_employer"], q1["ss_employer"] + q3["ss_employer"])
        self.assertEqual(totals["additional_medicare"], D("0.00"))
        self.assertEqual([r["run_id"] for r in summary["runs"]], ["RUN-1", "RUN-2", "RUN-3"])
        self.assertEqual(summary["runs"][0]["gross"], D("2000.00"))
        self.assertEqual(summary["runs"][1]["employee_count"], 2)
        self.assertEqual(summary["runs"][0]["status"], "draft")

    def test_bad_year_refused(self):
        for bad in (None, "abc", "2026.0", 1899, 2201, True):
            with self.assertRaises(PayrollSummaryError, msg=bad):
                yearly_summary(self.store, bad)

    def test_damaged_pay_runs_raise_summary_error(self):
        self.store.save_records('{"schema_version":1,"pay_runs":[{"bad":1}]}')
        with self.assertRaises(PayrollSummaryError):
            saved_runs(self.store)
        with self.assertRaises(PayrollSummaryError):
            yearly_summary(self.store, 2026)

    def test_csv_has_header_quarters_and_total(self):
        self._save(_run("RUN-1", date(2026, 2, 15), [emp()]))
        text = summary_csv(yearly_summary(self.store, 2026))
        lines = text.split("\n")
        self.assertEqual(lines[0], "Quarter,Runs,Employees,Gross,Federal income tax,Social Security employee,"
                                   "Medicare employee,Additional Medicare,Social Security employer,"
                                   "Medicare employer,FUTA employer,State income tax,Net pay")
        self.assertEqual(len(lines), 7)
        self.assertEqual(lines[6], "")
        self.assertTrue(lines[1].startswith("Q1,1,1,2000.00,156.15,"))
        self.assertTrue(lines[2].startswith("Q2,0,0,0.00,"))
        self.assertTrue(lines[5].startswith("TOTAL,1,1,2000.00,156.15,"))
        self.assertTrue(text.endswith("\n"))

    def test_read_only(self):
        self._save(_run("RUN-1", date(2026, 2, 15), [emp()]))
        before = self.store.load_records()
        yearly_summary(self.store, 2026)
        summary_csv(yearly_summary(self.store, 2026))
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(len(load_pay_runs(self.store)), 1)


if __name__ == "__main__":
    unittest.main()
