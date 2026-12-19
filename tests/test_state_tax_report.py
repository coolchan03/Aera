import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from aera.company import CompanyService
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, run_payroll
from aera import state_sales_tax_rates
from aera.state_tax_report import (StateTaxReportError, all_sales_tax_references, local_sales_taxes,
                                   payment_info, payment_report, remove_local_sales_tax, remove_state_info,
                                   report_csv, save_local_sales_tax, save_state_info, sales_tax_reference)
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

W4 = W4Inputs(step2_box=False, step3=D("0"), step4a=D("0"), step4b=D("0"), step4c=D("0"))
INFO = {"state": "TX", "agency": "Synthetic State Comptroller", "pay_url": "https://example.invalid/pay",
        "phone": "555-0100", "account_ref": "ACCT-1", "notes": "Typed by the owner",
        "source": "Synthetic test fixture"}


def emp(employee_id, state="TX", salary="2000.00"):
    return EmployeeInput(employee_id=employee_id, name=f"Synthetic {employee_id}", state=state,
                         filing_status="single", pay_periods=26, regular_hours=None, overtime_hours=D("0"),
                         hourly_rate=None, salary=D(salary), overtime_threshold=D("40"),
                         overtime_multiplier=D("1.5"), w4=W4, pretax=(), posttax=(), prior_ss=D("0"),
                         prior_medicare=D("0"), prior_futa=D("0"))


class StateTaxReportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "state-tax.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic State Tax")
        self.store = CompanyStore(self.path)
        save_pay_run(self.store, run_payroll("RUN-1", date(2026, 2, 15),
                                             [emp("E-1", "TX"), emp("E-2", "FL", "1000.00")],
                                             "Preparer A", 2026, StateRules()))
        save_pay_run(self.store, run_payroll("RUN-2", date(2026, 4, 15), [emp("E-1", "TX", "2500.00")],
                                             "Preparer A", 2026, StateRules()))

    def test_rows_group_by_state_and_quarter(self):
        report = payment_report(self.store, 2026)
        self.assertEqual([(r["state"], r["quarter"]) for r in report["rows"]],
                         [("FL", "Q1"), ("TX", "Q1"), ("TX", "Q2")])
        self.assertEqual(report["rows"][0]["gross"], D("1000.00"))
        self.assertEqual(report["rows"][1]["gross"], D("2000.00"))
        self.assertEqual(report["rows"][2]["gross"], D("2500.00"))
        self.assertEqual(report["rows"][1]["employee_count"], 1)
        for row in report["rows"]:
            self.assertEqual(row["state_income_tax"], D("0.00"))
        self.assertEqual(report["totals"], {"employee_count": 2, "gross": D("5500.00"),
                                            "state_income_tax": D("0.00")})
        self.assertEqual([s["state"] for s in report["states"]], ["FL", "TX"])
        self.assertEqual(report["missing_info"], ["FL", "TX"])
        self.assertIn("State unemployment tax and other state taxes are not calculated", " ".join(report["limits"]))

    def test_year_filter_and_bad_year(self):
        self.assertEqual(payment_report(self.store, 2026)["totals"]["gross"], D("5500.00"))
        self.assertEqual(payment_report(self.store, 2023)["rows"], [])
        empty = payment_report(self.store, 2024)
        self.assertEqual(empty["rows"], [])
        for bad in ("not-a-year", "", True, 1800, "2026.5"):
            with self.assertRaises(StateTaxReportError):
                payment_report(self.store, bad)

    def test_payment_info_save_read_remove(self):
        self.assertEqual(payment_info(self.store), {})
        saved = save_state_info(self.store, INFO)
        self.assertEqual(saved["state"], "TX")
        self.assertEqual(payment_info(self.store)["TX"]["agency"], "Synthetic State Comptroller")
        report = payment_report(self.store, 2026)
        self.assertEqual(report["missing_info"], ["FL"])
        tx = next(s for s in report["states"] if s["state"] == "TX")
        self.assertEqual(tx["info"]["pay_url"], "https://example.invalid/pay")
        # Upsert replaces the same state.
        changed = dict(INFO, agency="Synthetic Agency Two")
        save_state_info(self.store, changed)
        self.assertEqual(payment_info(self.store)["TX"]["agency"], "Synthetic Agency Two")
        self.assertEqual(len(payment_info(self.store)), 1)
        removed = remove_state_info(self.store, "TX")
        self.assertEqual(removed["state"], "TX")
        self.assertEqual(payment_info(self.store), {})
        with self.assertRaises(StateTaxReportError):
            remove_state_info(self.store, "TX")

    def test_payment_info_refusals_save_nothing(self):
        bad_inputs = (dict(INFO, state="texas"), dict(INFO, state=""), dict(INFO, agency=""),
                      dict(INFO, source=" "), dict(INFO, pay_url="ftp://example.invalid"),
                      dict(INFO, pay_url="https://example invalid"), dict(INFO, agency="x" * 121),
                      dict(INFO, notes=123), "not-a-dict")
        for fields in bad_inputs:
            with self.assertRaises(StateTaxReportError):
                save_state_info(self.store, fields)
        self.assertEqual(payment_info(self.store), {})
        save_state_info(self.store, INFO)
        with self.assertRaises(StateTaxReportError):
            save_state_info(self.store, dict(INFO, state="FL", agency=""))
        self.assertEqual(list(payment_info(self.store)), ["TX"])

    def test_damaged_saved_info_is_refused(self):
        store = self.store
        records = store.load_records()
        import json
        data = json.loads(records)
        data["state_tax_pay"] = {"states": {"TX": {"state": "FL", "agency": "A", "source": "S"}}}
        store.save_records(json.dumps(data))
        with self.assertRaises(StateTaxReportError):
            payment_info(self.store)

    def test_csv(self):
        save_state_info(self.store, INFO)
        text = report_csv(payment_report(self.store, 2026))
        lines = text.splitlines()
        self.assertEqual(lines[0], "State,Quarter,Employees,Gross wages,State income tax withheld")
        self.assertEqual(lines[1], "FL,Q1,1,1000.00,0.00")
        self.assertEqual(lines[2], "TX,Q1,1,2000.00,0.00")
        self.assertEqual(lines[3], "TX,Q2,1,2500.00,0.00")
        self.assertEqual(lines[4], "TOTAL,,2,5500.00,0.00")
        self.assertTrue(text.endswith("\n"))

    def test_sales_tax_reference_table(self):
        self.assertEqual(len(state_sales_tax_rates.JURISDICTIONS), 51)
        self.assertEqual(len(state_sales_tax_rates.BY_CODE), 51)
        self.assertEqual(len({row.name for row in state_sales_tax_rates.JURISDICTIONS}), 51)
        for row in state_sales_tax_rates.JURISDICTIONS:
            self.assertTrue(row.url.startswith("https://"), row.code)
            self.assertTrue(row.agency, row.code)
            self.assertEqual(row.checked, "2026-12-19")
            self.assertIn(row.local_tax, ("yes", "limited", "no", "unverified"))
            if row.rate_percent is not None:
                self.assertGreaterEqual(row.rate_percent, D("0"))
                self.assertLessEqual(row.rate_percent, D("20"))
        self.assertEqual(state_sales_tax_rates.BY_CODE["TX"].rate_percent, D("6.25"))
        self.assertEqual(state_sales_tax_rates.BY_CODE["CA"].rate_percent, D("7.25"))
        self.assertIsNone(state_sales_tax_rates.BY_CODE["OR"].rate_percent)
        self.assertIsNone(state_sales_tax_rates.BY_CODE["DE"].rate_percent)
        self.assertEqual(state_sales_tax_rates.BY_CODE["ME"].local_tax, "unverified")
        self.assertEqual(sales_tax_reference("tx")["name"], "Texas")
        self.assertEqual(sales_tax_reference("tx")["rate_percent"], D("6.25"))
        self.assertIsNotNone(sales_tax_reference("tx")["local_label"])
        self.assertIsNone(sales_tax_reference("ZZ"))
        self.assertEqual(len(all_sales_tax_references()), 51)
        report = payment_report(self.store, 2026)
        self.assertEqual(len(report["sales_tax_reference"]), 51)
        tx = next(s for s in report["states"] if s["state"] == "TX")
        self.assertEqual(tx["sales_tax_reference"]["agency"], "Texas Comptroller of Public Accounts")
        self.assertEqual(tx["local_sales_taxes"], [])
        self.assertIn("researched reference", " ".join(report["limits"]))

    def test_local_sales_tax_save_list_remove(self):
        self.assertEqual(local_sales_taxes(self.store), [])
        line = {"state": "TX", "locality": "Austin", "rate_percent": "8.25",
                "source": "Synthetic city finance page", "notes": "Typed by owner"}
        saved = save_local_sales_tax(self.store, line)
        self.assertEqual(saved, {"state": "TX", "locality": "Austin", "rate_percent": "8.25",
                                 "source": "Synthetic city finance page", "notes": "Typed by owner"})
        save_local_sales_tax(self.store, {"state": "TX", "locality": "austin", "rate_percent": "8.00",
                                          "source": "Synthetic city finance page", "notes": ""})
        rows = local_sales_taxes(self.store)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["rate_percent"], "8")
        self.assertEqual(rows[0]["locality"], "austin")
        save_local_sales_tax(self.store, {"state": "CA", "locality": "Example County", "rate_percent": "1.25",
                                          "source": "Synthetic county page"})
        rows = local_sales_taxes(self.store)
        self.assertEqual([(r["state"], r["locality"]) for r in rows],
                         [("CA", "Example County"), ("TX", "austin")])
        report = payment_report(self.store, 2026)
        self.assertEqual([(r["state"], r["locality"]) for r in report["local_sales_taxes"]],
                         [("CA", "Example County"), ("TX", "austin")])
        tx = next(s for s in report["states"] if s["state"] == "TX")
        self.assertEqual(len(tx["local_sales_taxes"]), 1)
        removed = remove_local_sales_tax(self.store, "TX", "AUSTIN")
        self.assertEqual(removed["locality"], "austin")
        self.assertEqual([r["state"] for r in local_sales_taxes(self.store)], ["CA"])
        with self.assertRaises(StateTaxReportError):
            remove_local_sales_tax(self.store, "TX", "Austin")

    def test_local_sales_tax_refusals_save_nothing(self):
        good = {"state": "TX", "locality": "Austin", "rate_percent": "8.25",
                "source": "Synthetic city finance page", "notes": ""}
        bad_inputs = (dict(good, state="texas"), dict(good, state=""), dict(good, locality=""),
                      dict(good, source=" "), dict(good, rate_percent=""), dict(good, rate_percent="abc"),
                      dict(good, rate_percent="-1"), dict(good, rate_percent="20.01"),
                      dict(good, rate_percent=True), dict(good, rate_percent=8.25),
                      dict(good, locality="x" * 121), dict(good, source="x" * 301), dict(good, notes="x" * 301),
                      dict(good, notes=123), "not-a-dict")
        for fields in bad_inputs:
            with self.assertRaises(StateTaxReportError):
                save_local_sales_tax(self.store, fields)
        self.assertEqual(local_sales_taxes(self.store), [])
        save_local_sales_tax(self.store, good)
        with self.assertRaises(StateTaxReportError):
            save_local_sales_tax(self.store, dict(good, locality="Dallas", rate_percent="25"))
        self.assertEqual(len(local_sales_taxes(self.store)), 1)

    def test_damaged_local_sales_tax_is_refused(self):
        import json
        records = self.store.load_records()
        data = json.loads(records)
        data["state_sales_tax"] = {"entries": {"TX|austin": {
            "state": "FL", "locality": "Austin", "rate_percent": "8.25", "source": "S"}}}
        self.store.save_records(json.dumps(data))
        with self.assertRaises(StateTaxReportError):
            local_sales_taxes(self.store)
        with self.assertRaises(StateTaxReportError):
            payment_report(self.store, 2026)

    def test_csv_includes_sales_tax_sections(self):
        save_local_sales_tax(self.store, {"state": "TX", "locality": "Austin", "rate_percent": "8.25",
                                          "source": "Synthetic city finance page", "notes": ""})
        text = report_csv(payment_report(self.store, 2026))
        self.assertIn("\nState sales tax reference (researched reference; not applied to invoices)\n", text)
        self.assertIn("State,Name,State rate percent,Rate kind,Local sales tax,Agency,Source URL,Checked,Note\n", text)
        self.assertIn("TX,Texas,6.25,Statewide sales tax,yes,Texas Comptroller of Public Accounts,"
                      "https://comptroller.texas.gov/taxes/sales/,2026-12-19,", text)
        self.assertIn("OR,Oregon,none,", text)
        self.assertIn("\nLocal sales tax rates (typed by you)\nState,Locality,Rate percent,Source,Notes\n", text)
        self.assertIn("TX,Austin,8.25,Synthetic city finance page,\n", text)
        self.assertTrue(text.endswith("\n"))


if __name__ == "__main__":
    unittest.main()
