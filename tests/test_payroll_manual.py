"""Acceptance cases from docs/reference/Aera_Implementation_Manual.md, run against the application, with the
standalone reference file as an independent second calculation. Synthetic data only."""
import csv
import importlib.util
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from aera import payroll_deposits, state_programs, state_returns, state_unemployment, state_withholding, tax_forms
from aera.payroll_v1 import (EmployeeInput, PayrollV1Error, StateRules, W4Inputs, approve_run, employee_result,
                             journal_for_run, pay_run_from_dict, pay_run_to_dict, run_payroll)
from aera.payroll_roles import PAYROLL_ROLES
from aera.state_withholding import StateWithholdingError, withholding

REFERENCE = Path(__file__).resolve().parents[1] / "docs" / "reference"
_spec = importlib.util.spec_from_file_location("aera_reference", REFERENCE / "Aera_Payroll_Reference.py")
reference = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reference)
ReferenceExamples = reference.Examples  # its own ten tests run with the suite

W4 = W4Inputs(False, D(0), D(0), D(0), D(0))


def employee(state="TX", wages="600", prior="0", **extra):
    prior = D(prior)
    values = dict(employee_id="E1", name="Test Employee", state=state, filing_status="single", pay_periods=52,
                  regular_hours=None, overtime_hours=D(0), hourly_rate=None, salary=D(wages),
                  overtime_threshold=D(40), overtime_multiplier=D("1.5"), w4=W4, prior_ss=prior,
                  prior_medicare=prior, prior_futa=prior, prior_suta=prior)
    values.update(extra)
    return EmployeeInput(**values)


def approved(run_id, day, *employees):
    run = run_payroll(run_id, date.fromisoformat(day), list(employees), "Preparer", 2026, StateRules())
    return pay_run_from_dict(pay_run_to_dict(approve_run(run, "Approver")))  # as saved and loaded


class FilingStatusTests(unittest.TestCase):
    def test_entry_screen_values_are_accepted_and_reach_the_state_tables(self):
        rules = StateRules()
        for short, long in (("mfj", "married"), ("hoh", "head_of_household"), ("mfs", "single")):
            a, b = (employee_result(employee("DE", "2000", filing_status=s), 2026, rules, date(2026, 7, 1))
                    for s in (short, long))
            self.assertEqual((a.income_tax, a.state_income_tax), (b.income_tax, b.state_income_tax))
        self.assertEqual(withholding("GA", D("2000"), 26, {}, "married", date(2026, 7, 1)),
                         withholding("GA", D("2000"), 26, {}, "mfj", date(2026, 7, 1)))


class UnemploymentTests(unittest.TestCase):
    def test_texas_batch_keeps_the_opening_wages(self):
        run = approved("R1", "2026-02-13", employee(prior="8800", suta_rate=D("2.7")))
        self.assertEqual(run.results[0].suta_employer, D("5.40"))
        result = state_returns.build_return([run], "TX", 2026, 1, "2.7")
        self.assertEqual((result.total_wages, result.total_excess_wages, result.total_due),
                         (D("600"), D("400"), D("5.40")))
        self.assertTrue(result.reconciled)

    def test_form_941_counts_opening_wages_and_annual_forms_still_refuse(self):
        run = approved("R1", "2026-02-13", employee(wages="1000", prior="184000"))
        self.assertEqual(tax_forms.form_941([run], 1)["5a"], D("500"))
        with self.assertRaises(tax_forms.TaxFormError):
            tax_forms.form_940([run])

    def test_mississippi_accrues_ui_and_training(self):
        run = approved("R1", "2026-02-13", employee("MS", prior="13800", suta_rate=D("1"), training_rate=D("0.2"),
                                                    state_allowances={"exemption_amount": "6000"}))
        r = run.results[0]
        self.assertEqual((r.suta_employer, r.training_employer), (D("2.00"), D("0.40")))
        result = state_returns.build_return([run], "MS", 2026, 1, "1", "0.2")
        self.assertEqual((result.total_due, result.payroll_training, result.reconciled),
                         (D("2.40"), D("0.40"), True))
        short = state_returns.build_return([run], "MS", 2026, 1, "1", "0.3")
        self.assertTrue(any("training contribution" in w for w in short.warnings))
        with self.assertRaises(PayrollV1Error):
            employee_result(employee("TX", training_rate=D("0.2")), 2026, StateRules())

    def test_delaware_uc8_worked_example(self):
        people = (("A", "800", "14200"), ("B", "1000", "0"), ("C", "500", "14500"))
        run = approved("R1", "2026-02-13", *(employee("DE", w, p, employee_id=i, name=i, suta_rate=D(1))
                                             for i, w, p in people))
        result = state_returns.build_return([run], "DE", 2026, 1, "1", credit="3")
        self.assertEqual((result.total_wages, result.total_excess_wages, result.total_taxable_wages,
                          result.ui_contribution, result.total_due), (2300, 1000, 1300, 13, 10))
        self.assertIn("Line 10 - Total due (lines 7 + 8 + 9)", dict(state_returns.worksheet_lines(result)))
        self.assertTrue(state_returns.pdf_bytes(result).startswith(b"%PDF"))
        with self.assertRaises(state_returns.StateReturnError):
            state_returns.build_return([run], "DE", 2026, 1, "1", credit="14")

    def test_zero_report_needs_confirmation(self):
        with self.assertRaises(state_returns.StateReturnError):
            state_returns.build_return([], "DE", 2026, 2, "1")
        result = state_returns.build_return([], "DE", 2026, 2, "1", zero_wages=True)
        self.assertEqual((result.total_wages, result.total_due), (0, 0))
        run = approved("R1", "2026-05-01", employee("DE", suta_rate=D(1)))
        with self.assertRaises(state_returns.StateReturnError):
            state_returns.build_return([run], "DE", 2026, 2, "1", zero_wages=True)

    def test_nevada_uses_the_2026_base(self):
        self.assertEqual(state_unemployment.contribution("NV", "2000", "43500", "2"), (D("200"), D("4.00")))

    def test_bases_agree_with_the_review_sheet(self):
        with open(REFERENCE / "Aera_UI_53.csv", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 53)
        for row in rows:
            self.assertEqual(state_unemployment.info(row["Code"])[0], D(row["Review_base_USD"]), row["Code"])


class WithholdingTests(unittest.TestCase):
    def test_new_mexico_matches_the_reference_tables(self):
        self.assertEqual(withholding("NM", D("1000"), 52, {"additional": "20"}, "married"), D("41.80"))
        frequencies, statuses = {1: 52, 2: 26, 3: 24, 4: 12}, {"a": "single", "b": "mfj", "c": "hoh"}
        for key, rows in reference.TABLES.items():
            if key == "3a":  # the reference file has 10.18 where the formula gives 18.10; checked below
                continue
            periods, status = frequencies[int(key[0])], statuses[key[1]]
            for low, _high, _base, _rate in rows:
                for wage in (D(low) - D("0.01"), D(low), D(low) + D("0.01")):
                    self.assertEqual(withholding("NM", wage, periods, {}, status),
                                     reference.nm_reference(key, str(wage)), (key, wage))

    def test_new_mexico_semimonthly_single_corrects_the_reference_typo(self):
        # 2026 annual single table: $434.50 at $24,550, so $18.10 semimonthly at $1,023.
        self.assertEqual(withholding("NM", D("1100"), 24, {}, "single"), D("21.41"))

    def test_massachusetts_matches_the_reference(self):
        answers = {"exemptions": 1, "fica_now": "76.50", "fica_used": "1990"}
        self.assertEqual(withholding("MA", D("1000"), 52, answers), D("45.25"))
        for periods in (52, 26, 27, 24, 12):
            for wage in ("150", "700", "5000", "100000"):
                for exemptions in (0, 1, 3):
                    for head in (False, True):
                        answers = {"exemptions": exemptions, "fica_now": "50", "fica_used": "0"}
                        self.assertEqual(
                            withholding("MA", D(wage), periods, answers, "hoh" if head else "single"),
                            reference.ma_regular(wage, periods, exemptions, "50", "0", hoh=head),
                            (periods, wage, exemptions, head))

    def test_massachusetts_in_a_pay_run(self):
        r = employee_result(employee("MA", "1000", state_allowances={"exemptions": 1}), 2026, StateRules())
        self.assertEqual(r.state_income_tax,
                         reference.ma_regular("1000", 52, 1, str(r.ss_employee + r.medicare_employee), "0"))

    def test_indiana_rounds_each_wh4_line(self):
        answers = {"exemptions": 5, "dependents": 3, "first_time_dependents": 1, "adopted": 2}
        self.assertEqual(withholding("IN", D("800.30"), 52, dict(answers, local_rate="1")), D("18.69"))

    def test_every_supported_state_has_its_own_rule(self):
        for state in state_withholding.SUPPORTED:
            answers = {"block_a": 0, "local_rate": "3", "exemption": "S", "personal": 1, "line1": 0,
                       "fica_now": "0", "fica_used": "0"}
            withholding(state, D("1000"), 26, answers, "single", date(2026, 7, 1), D("50"))
        with self.assertRaises(StateWithholdingError):
            withholding("ZZ", D("1000"), 26, {})


class StateProgramTests(unittest.TestCase):
    def amounts(self, state, wages="1000", prior="0", **kw):
        return {c: (e, r) for c, e, r in state_programs.contributions(state, D(wages), D(prior), **kw)}

    def test_manual_examples(self):
        self.assertEqual(self.amounts("AK")["AK-UI"][0], D("5.00"))
        self.assertEqual(self.amounts("PA", prior="12000")["PA-UC"][0], D("0.70"))
        self.assertEqual([v[0] for v in self.amounts("NJ", "2000").values()],
                         [D("7.65"), D("0.85"), D("3.80"), D("4.60")])
        self.assertEqual(self.amounts("CA", prior="6800")["CA-SDI"][0], D("13.00"))
        self.assertEqual(self.amounts("RI")["RI-TDI"][0], D("11.00"))
        self.assertEqual(self.amounts("CT")["CT-PL"][0], D("5.00"))
        self.assertEqual(self.amounts("DC")["DC-PFL"], (D("0"), D("7.50")))
        self.assertEqual(self.amounts("MA", size=25)["MA-PFML"], (D("4.60"), D("4.20")))
        self.assertEqual(self.amounts("OR", size=25)["OR-PFML"], (D("6.00"), D("4.00")))
        self.assertEqual(self.amounts("WA", size=50)["WA-PFML"], (D("8.07"), D("3.23")))
        self.assertEqual(self.amounts("WA")["WA-CARES"][0], D("5.80"))
        self.assertEqual(self.amounts("MN")["MN-PL"], (D("4.40"), D("4.40")))
        self.assertEqual(self.amounts("DE", size=10)["DE-PL"], (D("1.60"), D("1.60")))
        self.assertEqual(self.amounts("DE", size=25)["DE-PL"], (D("4.00"), D("4.00")))
        self.assertEqual(self.amounts("NY", prior=str(D("410") / D("0.00432")))["NY-PFL"][0], D("1.91"))

    def test_headcount_and_exemptions(self):
        self.assertEqual(self.amounts("ME")["ME-PFML"], (D("5.00"), None))
        self.assertEqual(self.amounts("ME", size=14)["ME-PFML"], (D("5.00"), D("0")))
        self.assertEqual(self.amounts("DE", size=9), {})
        self.assertNotIn("WA-CARES", self.amounts("WA", exempt=("WA-CARES",)))
        with self.assertRaises(state_programs.StateProgramError):
            self.amounts("WA", exempt=("TYPO",))

    def test_pay_run_deducts_and_the_journal_balances(self):
        run = approved("R1", "2026-02-13", employee("WA", "1000", employer_size=60, suta_rate=D(1)))
        r = run.results[0]
        self.assertEqual(r.programs_employee, D("13.87"))
        self.assertEqual(r.net_pay, D("1000") - r.income_tax - r.ss_employee - r.medicare_employee - D("13.87"))
        accounts = {role.key: role.key for role in PAYROLL_ROLES}
        journal = journal_for_run(run, accounts)
        self.assertEqual(sum(v for _a, v in journal.lines), 0)
        self.assertEqual(dict(journal.lines)["deductions"], D("-17.10"))


class DepositTests(unittest.TestCase):
    def test_due_dates(self):
        day = date.fromisoformat
        # Wednesday to Friday paydays: the next Wednesday. Saturday to Tuesday: the next Friday.
        self.assertEqual(payroll_deposits.semiweekly_due(day("2026-03-11")), day("2026-03-18"))
        self.assertEqual(payroll_deposits.semiweekly_due(day("2026-03-14")), day("2026-03-20"))
        self.assertEqual(payroll_deposits.semiweekly_due(day("2026-05-22")), day("2026-05-28"))  # Memorial Day
        self.assertEqual(payroll_deposits.monthly_due(day("2026-07-31")), day("2026-08-17"))  # 15th is Saturday

    def test_futa_carries_until_over_500(self):
        def run(number, day, count):
            people = [employee(wages="7000", employee_id=f"{number}-{n}") for n in range(count)]
            return approved(f"R{number}", day, *people)

        rows = payroll_deposits.futa_deposits([run(1, "2026-01-09", 10), run(2, "2026-04-10", 3)])
        self.assertEqual(rows, ((1, D("0"), None, D("420.00")), (2, D("546.00"), date(2026, 7, 31), D("0"))))

    def test_next_day_rule(self):
        run = approved("R1", "2026-01-09", employee(wages="500000"))
        self.assertEqual(payroll_deposits.form941_deposits([run])[0][4], date(2026, 1, 12))


class W2StateRowTests(unittest.TestCase):
    def test_two_states_are_reported_separately(self):
        first = approved("R1", "2026-02-13", employee("DE", "10000", pay_periods=12, suta_rate=D(1)))
        second = approved("R2", "2026-06-13", employee("GA", "5000", "10000", pay_periods=12))
        rows = tax_forms.form_w2([first, second], "E1")["state_rows"]
        self.assertEqual([(s, w) for s, w, _t in rows], [("DE", D("10000")), ("GA", D("5000"))])


if __name__ == "__main__":
    unittest.main()
