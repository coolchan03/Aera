"""Opt-in state payroll costs (SUTA and leave programs) from the sourced 2026 table.
Synthetic employees and company only. No tax value is added in this file.
"""
from datetime import date
from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from aera.company import CompanyService
from aera.models import AccountView, BookView
from aera.payroll_posting import POSTED, approve_saved_pay_run, post_saved_pay_run
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_setup import (PayrollSetupError, create_saved_pay_run, employee_input_from_setup,
                               save_employee_setup, validate_employee_setup)
from aera.payroll_summary import summary_csv, yearly_summary
from aera.payroll_v1 import (EmployeeInput, PayrollV1Error, StateRules, W4Inputs, approve_run,
                             employee_result, journal_for_run, pay_run_from_dict, pay_run_to_dict,
                             run_payroll, state_cost_amounts)
from aera.storage import CompanyStore
from test_payroll_posting import COMPANY, TYPES, account_ids
from test_payroll_posting_service import ControlledEngine, META

W4 = W4Inputs(False, D("0"), D("0"), D("0"), D("0"))
OLD_ACCOUNTS = {k: k for k in ("wages", "employer_tax", "withholding", "fica", "futa",
                               "deductions", "net_pay")}
STATE_TYPES = {**TYPES, "state_unemployment": "LIABILITY", "state_leave": "LIABILITY"}


class StateControlledEngine(ControlledEngine):
    def __init__(self, accounts, outcome=None):
        super().__init__(accounts, outcome)
        self.book = BookView(COMPANY, "USD", 100, tuple(
            AccountView(accounts[key], COMPANY, "USD", 100, kind)
            for key, kind in STATE_TYPES.items()))


def emp(**changes):
    base = dict(employee_id="E-1", name="Synthetic Employee", state="TX", filing_status="single",
                pay_periods=26, regular_hours=None, overtime_hours=D("0"), hourly_rate=None,
                salary=D("2000.00"), overtime_threshold=D("40"), overtime_multiplier=D("1.5"), w4=W4)
    base.update(changes)
    return EmployeeInput(**base)


class StateCostCalculationTests(unittest.TestCase):
    def test_old_employee_input_still_has_zero_state_costs(self):
        result = employee_result(emp(), 2026, StateRules())
        self.assertEqual((result.suta_employer, result.leave_employee, result.leave_employer),
                         (D("0.00"), D("0.00"), D("0.00")))

    def test_tx_suta_uses_sourced_new_employer_rate_and_respects_wage_base(self):
        first = employee_result(emp(state="TX", include_state_costs=True), 2026, StateRules())
        self.assertEqual(first.suta_employer, D("54.00"))  # 2,000 x 2.7%
        near_base = employee_result(emp(state="TX", include_state_costs=True,
                                         prior_state_wages="8000"), 2026, StateRules())
        self.assertEqual(near_base.suta_employer, D("27.00"))  # 1,000 left x 2.7%
        at_base = employee_result(emp(state="TX", include_state_costs=True,
                                      prior_state_wages="9000"), 2026, StateRules())
        self.assertEqual(at_base.suta_employer, D("0.00"))

    def test_state_costs_use_gross_wages_before_pretax_deductions(self):
        with_deduction = employee_result(
            emp(state="TX", include_state_costs=True, pretax=(("health", D("100.00")),)), 2026,
            StateRules())
        self.assertEqual(with_deduction.suta_employer, D("54.00"))

    def test_missing_new_employer_rate_refuses_unless_a_rate_is_typed(self):
        with self.assertRaises(PayrollV1Error) as raised:
            employee_result(emp(state="WA", include_state_costs=True), 2026, StateRules())
        self.assertIn("no single published new-employer SUTA rate", str(raised.exception))
        result = employee_result(
            emp(state="WA", include_state_costs=True, suta_rate="1.5"), 2026, StateRules())
        self.assertEqual(result.suta_employer, D("30.00"))  # 2,000 x typed 1.5%
        self.assertEqual(result.leave_employee, D("27.74"))  # 16.14 PFML + 11.60 WA Cares
        self.assertEqual(result.leave_employer, D("6.46"))  # PFML standard employer 0.3228%

    def test_small_employer_uses_the_published_small_employer_leave_rate(self):
        result = employee_result(
            emp(state="WA", include_state_costs=True, suta_rate="1.5", employer_size="small"),
            2026, StateRules())
        self.assertEqual(result.leave_employee, D("27.74"))
        self.assertEqual(result.leave_employer, D("0.00"))

    def test_alaska_wage_base_limits_both_suta_and_employee_leave(self):
        result = employee_result(
            emp(state="AK", include_state_costs=True, prior_state_wages="53000"), 2026,
            StateRules())
        self.assertEqual(result.suta_employer, D("12.00"))  # 1,200 left x 1.0%
        self.assertEqual(result.leave_employee, D("6.00"))  # 1,200 left x 0.5%
        self.assertEqual(result.leave_employer, D("0.00"))

    def test_leave_employee_contribution_reduces_net_pay(self):
        result = employee_result(
            emp(state="WA", include_state_costs=True, suta_rate="1.5"), 2026, StateRules())
        self.assertEqual(result.net_pay, D("2000.00") - result.income_tax - result.ss_employee
                         - result.medicare_employee - result.additional_medicare - D("27.74"))

    def test_annual_employee_leave_caps_use_prior_program_amounts(self):
        employee = emp(state="NY", include_state_costs=True, prior_leave_employee={
            "Disability Benefits (DBL)": "31.00", "Paid Family Leave (PFL)": "411.00"})
        suta, leave_employee, leave_employer = state_cost_amounts(employee, D("2000.00"), 2026)
        self.assertEqual(suta, D("82.00"))  # NY 4.1% x 2,000
        self.assertEqual(leave_employee, D("1.11"))  # 0.20 left DBL cap + 0.91 left PFL cap
        self.assertEqual(leave_employer, D("0.00"))

    def test_scalar_prior_leave_refuses_for_a_state_with_multiple_programs(self):
        employee = emp(state="NY", include_state_costs=True, prior_leave_employee="1.00")
        with self.assertRaises(PayrollV1Error) as raised:
            state_cost_amounts(employee, D("2000.00"), 2026)
        self.assertIn("mapping by program name", str(raised.exception))

    def test_unsourced_year_and_bad_options_refuse(self):
        with self.assertRaises(PayrollV1Error):
            state_cost_amounts(emp(state="TX", include_state_costs=True), D("2000.00"), 2027)
        with self.assertRaises(PayrollV1Error):
            employee_result(emp(state="TX", include_state_costs=True, employer_size="giant"),
                            2026, StateRules())
        with self.assertRaises(PayrollV1Error):
            employee_result(emp(state="TX", include_state_costs=True, prior_state_wages="-1"),
                            2026, StateRules())
        with self.assertRaises(PayrollV1Error):
            employee_result(emp(state="TX", include_state_costs=True, prior_leave_employee={
                "No Such Program": "1.00"}), 2026, StateRules())

    def test_saved_run_decoding_without_state_cost_keys_defaults_to_zero(self):
        result = employee_result(emp(), 2026, StateRules())
        run = approve_run(run_payroll("RUN-OLD", date(2026, 6, 15), (emp(),), "Prep", 2026,
                                      StateRules()), "Approver")
        data = pay_run_to_dict(run)
        for key in ("suta_employer", "leave_employee", "leave_employer"):
            del data["results"][0][key]
        loaded = pay_run_from_dict(data)
        self.assertEqual(loaded.results[0].suta_employer, D("0"))
        self.assertEqual(loaded.results[0].leave_employee, D("0"))
        self.assertEqual(loaded.results[0].leave_employer, D("0"))
        self.assertEqual(result.suta_employer, D("0.00"))


class StateCostJournalAndPostingTests(unittest.TestCase):
    def _approved_wa_run(self):
        run = run_payroll("RUN-WA", date(2026, 6, 15), (
            emp(state="WA", include_state_costs=True, suta_rate="1.5"),), "Preparer A", 2026,
            StateRules())
        return approve_run(run, "Approver B")

    def test_journal_needs_optional_state_accounts_only_when_costs_are_nonzero(self):
        run = self._approved_wa_run()
        with self.assertRaises(PayrollV1Error) as raised:
            journal_for_run(run, OLD_ACCOUNTS)
        self.assertIn("state_unemployment", str(raised.exception))
        self.assertIn("state_leave", str(raised.exception))
        one_missing = dict(OLD_ACCOUNTS, state_unemployment="acct-suta")
        with self.assertRaises(PayrollV1Error) as raised:
            journal_for_run(run, one_missing)
        self.assertIn("state_leave", str(raised.exception))
        accounts = dict(OLD_ACCOUNTS, state_unemployment="state_unemployment",
                        state_leave="state_leave")
        journal = journal_for_run(run, accounts)
        self.assertTrue(journal.balanced)
        self.assertEqual(sum(amount for _, amount in journal.lines), D("0"))
        lines = dict(journal.lines)
        self.assertEqual(lines["state_unemployment"], D("-30.00"))
        self.assertEqual(lines["state_leave"], D("-34.20"))  # 27.74 employee + 6.46 employer
        result = run.results[0]
        old_employer_tax = result.ss_employer + result.medicare_employer + result.futa_employer
        self.assertEqual(lines["employer_tax"], old_employer_tax + D("30.00") + D("6.46"))

    def test_journal_old_run_still_works_without_optional_state_accounts(self):
        run = approve_run(run_payroll("RUN-TX", date(2026, 6, 15), (emp(),), "Preparer A", 2026,
                                      StateRules()), "Approver B")
        journal = journal_for_run(run, OLD_ACCOUNTS)
        self.assertTrue(journal.balanced)

    def test_posting_state_costs_uses_optional_accounts_and_controlled_engine(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "state-costs.aera"
        store = CompanyStore.create(path, META, b"controlled fixture")
        draft = run_payroll("RUN-STATE-1", date(2026, 6, 15), (
            emp(state="TX", include_state_costs=True),), "Preparer A", 2026, StateRules())
        save_pay_run(store, draft)
        approve_saved_pay_run(CompanyStore(path), "RUN-STATE-1", "Approver B")
        accounts = {**account_ids(), "state_unemployment": "f" * 32, "state_leave": "e" * 32}
        engine = StateControlledEngine(accounts, "d" * 32)
        posted = post_saved_pay_run(
            CompanyService(engine), path, "RUN-STATE-1", accounts,
            expected_generation=CompanyStore(path).read().generation, actor="payroll-test",
            approved=True)
        self.assertEqual((posted.journal_status, posted.native_transaction_id), (POSTED, "d" * 32))
        self.assertEqual(len(engine.posts), 1)
        saved = load_pay_runs(CompanyStore(path))[0]
        self.assertEqual(saved.results[0].suta_employer, D("54.00"))

    def test_summary_and_optional_state_csv_columns(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "summary.aera"
        store = CompanyStore.create(path, META, b"controlled fixture")
        run = run_payroll("RUN-SUM-STATE", date(2026, 6, 15), (
            emp(state="TX", include_state_costs=True),), "Preparer A", 2026, StateRules())
        save_pay_run(store, run)
        summary = yearly_summary(CompanyStore(path), 2026)
        self.assertEqual(summary["totals"]["suta_employer"], D("54.00"))
        self.assertEqual(summary["totals"]["leave_employee"], D("0.00"))
        old_text = summary_csv(summary)
        self.assertTrue(old_text.split("\n")[0].endswith("State income tax,Net pay"))
        full_text = summary_csv(summary, include_state_costs=True)
        self.assertTrue(full_text.split("\n")[0].endswith(
            "State income tax,Net pay,SUTA employer,State leave employee,State leave employer"))
        total_row = full_text.split("\n")[5]
        self.assertTrue(total_row.startswith("TOTAL,1,1,2000.00,"))
        self.assertTrue(total_row.endswith(",54.00,0.00,0.00"))


class StateCostSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "setup.aera"
        self.store = CompanyStore.create(self.path, META, b"controlled fixture")

    def fields(self, **changes):
        base = {"employee_id": "E-1", "name": "Synthetic Employee", "state": "TX",
                "filing_status": "single", "pay_periods": 26, "pay_type": "salary",
                "salary": "2000.00"}
        base.update(changes)
        return base

    def test_saved_setup_accepts_state_cost_fields_and_creates_run(self):
        saved = save_employee_setup(self.store, self.fields(
            include_state_costs=True, suta_rate="1.5", suta_construction=False,
            employer_size="standard", prior_state_wages="8000"))
        self.assertTrue(saved["include_state_costs"])
        self.assertEqual(saved["suta_rate"], "1.5")
        self.assertEqual(saved["prior_state_wages"], "8000.00")
        employee = employee_input_from_setup(saved)
        self.assertEqual(employee.suta_rate, D("1.5"))
        self.assertEqual(employee.prior_state_wages, D("8000.00"))
        self.assertTrue(employee.include_state_costs)
        run = create_saved_pay_run(
            self.store, run_id="RUN-SETUP-STATE", pay_date=date(2026, 6, 15),
            employee_ids=["E-1"], preparer="Preparer A", year=2026, rules=StateRules(),
            prior={"E-1": {"prior_state_wages": "9000"}})
        self.assertEqual(run.results[0].suta_employer, D("0.00"))

    def test_saved_prior_leave_mapping_converts_to_decimal_map(self):
        saved = save_employee_setup(self.store, self.fields(state="NY", prior_leave_employee={
            "Disability Benefits (DBL)": "1.00", "Paid Family Leave (PFL)": "2.00"}))
        self.assertEqual(saved["prior_leave_employee"], {
            "Disability Benefits (DBL)": "1.00", "Paid Family Leave (PFL)": "2.00"})
        employee = employee_input_from_setup(saved)
        self.assertEqual(employee.prior_leave_employee, {
            "Disability Benefits (DBL)": D("1.00"), "Paid Family Leave (PFL)": D("2.00")})

    def test_old_saved_setup_without_state_fields_loads_with_disabled_costs(self):
        saved = save_employee_setup(self.store, self.fields())
        self.assertFalse(saved["include_state_costs"])
        self.assertIsNone(saved["suta_rate"])
        self.assertEqual(saved["employer_size"], "standard")
        employee = employee_input_from_setup(saved)
        self.assertFalse(employee.include_state_costs)
        self.assertIsNone(employee.suta_rate)
        run = create_saved_pay_run(
            self.store, run_id="RUN-SETUP-OLD", pay_date=date(2026, 6, 15),
            employee_ids=["E-1"], preparer="Preparer A", year=2026, rules=StateRules())
        self.assertEqual(run.results[0].suta_employer, D("0.00"))

    def test_bad_state_cost_setup_fields_refuse(self):
        bad = [dict(include_state_costs="yes"), dict(suta_rate="25"), dict(suta_rate="x"),
               dict(suta_construction="no"), dict(employer_size="giant"),
               dict(prior_state_wages="-1"), dict(prior_leave_employee="x"),
               dict(prior_leave_employee={"": "1.00"}),
               dict(prior_leave_employee={"Program A": "-1"})]
        for changes in bad:
            with self.subTest(changes=changes):
                with self.assertRaises(PayrollSetupError):
                    save_employee_setup(self.store, self.fields(**changes))


if __name__ == "__main__":
    unittest.main()
