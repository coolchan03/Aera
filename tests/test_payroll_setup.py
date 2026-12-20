"""Saved employee payroll setup, pay-run creation and deposit instruction CSV tests.
Synthetic company and employee data only; no tax value is added here.
"""
from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from aera.payroll_run_store import load_all_pay_runs, load_pay_runs
from aera.payroll_setup import (DIRECT_DEPOSIT_NOTICE, PayrollSetupError, create_saved_pay_run,
                               direct_deposit_instruction_csv, effective_rule_for,
                               employee_input_from_setup, get_employee_setup, list_employee_setups,
                               remove_employee_setup, save_employee_setup,
                               validate_employee_setup)
from aera.payroll_v1 import StateRules
from aera.storage import CompanyStore

META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Synthetic setup company",
        "currency": "USD", "fraction": 100, "template": "business", "fiscal_year_start_month": 1,
        "security": "plaintext-development", "native_engine": {"name": "test-double-only"}}


def fields(**changes):
    base = {
        "employee_id": "E-1", "name": "Synthetic Employee", "state": "TX", "filing_status": "single",
        "pay_periods": 26, "pay_type": "salary", "salary": "2000.00",
    }
    base.update(changes)
    return base


class PayrollSetupStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "setup.aera"
        self.store = CompanyStore.create(self.path, META, b"controlled fixture")

    def test_save_list_get_and_remove_employee_setup(self):
        saved = save_employee_setup(self.store, fields(pretax={"health": "50.00"},
                                                       posttax=[["garnishment", "10.00"]],
                                                       w4_step2_box=True, w4_step3="20.00"))
        self.assertEqual(saved["employee_id"], "E-1")
        self.assertEqual(saved["state"], "TX")
        self.assertEqual(saved["pretax"], [["health", "50.00"]])
        self.assertEqual(saved["posttax"], [["garnishment", "10.00"]])
        self.assertEqual([item["employee_id"] for item in list_employee_setups(self.store)], ["E-1"])
        self.assertEqual(get_employee_setup(self.store, "E-1"), saved)
        save_employee_setup(self.store, fields(name="Updated Synthetic"), employee_id="E-1")
        self.assertEqual(len(list_employee_setups(self.store)), 1)
        self.assertEqual(get_employee_setup(self.store, "E-1")["name"], "Updated Synthetic")
        remove_employee_setup(self.store, "E-1")
        self.assertEqual(list_employee_setups(self.store), [])
        with self.assertRaises(PayrollSetupError):
            get_employee_setup(self.store, "E-1")

    def test_validation_refuses_bad_fields_and_never_saves(self):
        bad = [
            dict(state="Texas"), dict(filing_status="nope"), dict(pay_periods=0),
            dict(pay_periods=True), dict(pay_type="commission"), dict(salary="-1"),
            dict(salary="not money"), dict(salary=None), dict(w4_step2_box="yes"),
            dict(w4_step3="-1"), dict(pretax={"health": "0"}), dict(pretax={"health": "x"}),
            dict(pretax=[["a", "1"], ["a", "2"]]), dict(state_allowances=-1),
            dict(employee_status="gone"), dict(extra="not checked"),
        ]
        for index, changes in enumerate(bad):
            with self.subTest(changes=changes):
                with self.assertRaises(PayrollSetupError):
                    save_employee_setup(self.store, fields(**changes))
        self.assertEqual(list_employee_setups(self.store), [])

    def test_hourly_setup_requires_rate_and_hours_and_converts_to_input(self):
        bad = fields(pay_type="hourly", salary=None, hourly_rate="20")
        bad["regular_hours"] = "-1"
        with self.assertRaises(PayrollSetupError):
            validate_employee_setup(bad)
        saved = save_employee_setup(self.store, fields(
            pay_type="hourly", salary=None, hourly_rate="20", regular_hours="45",
            overtime_hours="2", pretax={"health": "10.00"}, state_allowances=1))
        employee = employee_input_from_setup(saved, prior_ss="1000.00")
        self.assertEqual(employee.hourly_rate, "20")
        self.assertEqual(employee.regular_hours, "45")
        self.assertEqual(employee.overtime_hours, Decimal("2"))
        self.assertEqual(employee.pretax, (("health", Decimal("10.00")),))
        self.assertEqual(employee.prior_ss, Decimal("1000.00"))
        self.assertEqual(employee.state_allowances, 1)
        with self.assertRaises(PayrollSetupError):
            validate_employee_setup(fields(salary=None, pay_type="hourly"))

    def test_inactive_employee_setup_refuses_conversion(self):
        saved = save_employee_setup(self.store, fields(employee_status="inactive"))
        with self.assertRaises(PayrollSetupError):
            employee_input_from_setup(saved)

    def test_deposit_splits_must_add_up_to_100_and_need_a_direct_deposit_label(self):
        bad = [
            [{"method": "direct_deposit", "account_ref": "", "percent": "100"}],
            [{"method": "direct_deposit", "account_ref": "1234", "percent": "60"},
             {"method": "check", "account_ref": "", "percent": "30"}],
            [{"method": "direct_deposit", "account_ref": "1234", "percent": "0"},
             {"method": "check", "account_ref": "", "percent": "100"}],
            [{"method": "wire", "account_ref": "x", "percent": "100"}],
            [{"method": "check", "account_ref": "", "percent": "100", "extra": "x"}],
        ]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(PayrollSetupError):
                    validate_employee_setup(fields(deposit_splits=value))
        saved = validate_employee_setup(fields(deposit_splits=[
            {"method": "direct_deposit", "account_ref": "last-4 1234", "percent": "60"},
            {"method": "check", "account_ref": "", "percent": "40"}]))
        self.assertEqual(len(saved["deposit_splits"]), 2)

    def test_effective_rule_lookup_refuses_missing_overlap_and_bad_dates(self):
        records = [
            {"effective_from": "2026-01-01", "effective_to": "2026-12-31", "rule": "A"},
            {"effective_from": "2027-01-01", "rule": "B"},
        ]
        self.assertEqual(effective_rule_for(records, "2026-06-01")["rule"], "A")
        self.assertEqual(effective_rule_for(records, date(2027, 3, 1))["rule"], "B")
        with self.assertRaises(PayrollSetupError):
            effective_rule_for(records, "2025-12-31")
        with self.assertRaises(PayrollSetupError):
            effective_rule_for([records[0], {"effective_from": "2026-06-01"}], "2026-07-01")
        with self.assertRaises(PayrollSetupError):
            effective_rule_for([{"effective_from": "not-a-date"}], "2026-01-01")
        with self.assertRaises(PayrollSetupError):
            effective_rule_for([{"effective_from": "2026-02-01", "effective_to": "2026-01-01"}],
                               "2026-01-15")
        with self.assertRaises(PayrollSetupError):
            effective_rule_for([], "2026-01-01")
        with self.assertRaises(PayrollSetupError):
            effective_rule_for(records, "not-a-date")


class SavedPayRunFromSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "setup.aera"
        self.store = CompanyStore.create(self.path, META, b"controlled fixture")
        save_employee_setup(self.store, fields(deposit_splits=[
            {"method": "direct_deposit", "account_ref": "last-4 1234", "percent": "60"},
            {"method": "check", "account_ref": "", "percent": "40"}]))

    def test_create_saved_pay_run_uses_run_payroll_and_refuses_duplicate(self):
        run = create_saved_pay_run(self.store, run_id="RUN-SETUP-1", pay_date=date(2026, 6, 15),
                                   employee_ids=["E-1"], preparer="Preparer A", year=2026,
                                   rules=StateRules())
        self.assertEqual(run.status, "draft")
        self.assertEqual(run.results[0].gross, Decimal("2000.00"))
        self.assertEqual(run.results[0].state_income_tax, Decimal("0.00"))
        self.assertEqual([item.run_id for item in load_pay_runs(self.store)], ["RUN-SETUP-1"])
        with self.assertRaises(PayrollSetupError) as raised:
            create_saved_pay_run(self.store, run_id="RUN-SETUP-1", pay_date=date(2026, 6, 15),
                                 employee_ids=["E-1"], preparer="Preparer A", year=2026,
                                 rules=StateRules())
        self.assertIn("already exists", str(raised.exception))
        self.assertEqual(len(load_all_pay_runs(self.store)), 1)

    def test_create_saved_pay_run_refuses_missing_employee_and_duplicate_ids(self):
        with self.assertRaises(PayrollSetupError):
            create_saved_pay_run(self.store, run_id="RUN-X", pay_date=date(2026, 6, 15),
                                 employee_ids=["E-NOPE"], preparer="Preparer A", year=2026,
                                 rules=StateRules())
        with self.assertRaises(PayrollSetupError):
            create_saved_pay_run(self.store, run_id="RUN-Y", pay_date=date(2026, 6, 15),
                                 employee_ids=["E-1", "E-1"], preparer="Preparer A", year=2026,
                                 rules=StateRules())
        self.assertEqual(load_pay_runs(self.store), ())

    def test_direct_deposit_instruction_csv_splits_net_pay_to_exact_cents(self):
        run = create_saved_pay_run(self.store, run_id="RUN-SETUP-2", pay_date=date(2026, 6, 15),
                                   employee_ids=["E-1"], preparer="Preparer A", year=2026,
                                   rules=StateRules())
        net = run.results[0].net_pay
        text = direct_deposit_instruction_csv(self.store, run)
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], "employee_id,employee_name,method,account_ref,amount,note")
        self.assertEqual(len(lines), 3)
        rows = [line.split(",") for line in lines[1:]]
        self.assertEqual([row[2] for row in rows], ["direct_deposit", "check"])
        self.assertEqual(rows[0][3], "last-4 1234")
        self.assertEqual(sum(Decimal(row[4]) for row in rows), net)
        self.assertTrue(all(DIRECT_DEPOSIT_NOTICE in line for line in lines[1:]))
        self.assertIn("not an ACH file", DIRECT_DEPOSIT_NOTICE)
        self.assertNotIn("routing", text.lower().split("note")[0])

    def test_employee_without_setup_or_splits_gets_one_check_row(self):
        save_employee_setup(self.store, fields(employee_id="E-2", name="No Plan Synthetic"))
        run = create_saved_pay_run(self.store, run_id="RUN-SETUP-3", pay_date=date(2026, 6, 15),
                                   employee_ids=["E-2"], preparer="Preparer A", year=2026,
                                   rules=StateRules())
        text = direct_deposit_instruction_csv(self.store, run)
        rows = [line.split(",") for line in text.strip().splitlines()[1:]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], "check")
        self.assertEqual(Decimal(rows[0][4]), run.results[0].net_pay)


if __name__ == "__main__":
    unittest.main()
