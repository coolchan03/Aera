import unittest
from datetime import date
from decimal import Decimal

from aera.payroll_v1 import (EmployeeInput, PayrollV1Error, W4Inputs, approve_run, employee_result,
                             journal_for_run, run_payroll, StateRules)

D = Decimal
PERIODS = 26  # biweekly
ACCOUNTS = {k: f"acct-{k}" for k in ("wages", "employer_tax", "benefit", "withholding", "fica", "futa",
                                     "deductions", "net_pay", "benefit_payable")}
W4 = W4Inputs(step2_box=False, step3=D("0"), step4a=D("0"), step4b=D("0"), step4c=D("0"))


def emp(**changes):
    base = dict(employee_id="E-1", name="Synthetic Employee", state="TX", filing_status="single",
                pay_periods=PERIODS, regular_hours=None, overtime_hours=D("0"), hourly_rate=None,
                salary=D("2000.00"), overtime_threshold=D("40"), overtime_multiplier=D("1.5"),
                w4=W4, pretax=(), posttax=(), prior_ss=D("0"), prior_medicare=D("0"), prior_futa=D("0"))
    base.update(changes)
    return EmployeeInput(**base)


def no_tax_confirmed():
    return StateRules()  # sourced table in tax_rules (TX, FL, NV, SD confirmed)


class GrossAndTaxTests(unittest.TestCase):
    def test_salary_gross_and_federal_taxes_match_worked_example(self):
        r = employee_result(emp(), 2026, no_tax_confirmed())
        self.assertEqual(r.gross, D("2000.00"))
        self.assertEqual(r.income_tax, D("156.15"))   # single, Step 2 unchecked: adjusted 43,400
        self.assertEqual(r.ss_employee, D("124.00"))
        self.assertEqual(r.medicare_employee, D("29.00"))
        self.assertEqual(r.ss_employer, D("124.00"))
        self.assertEqual(r.net_pay, D("2000.00") - D("156.15") - D("124.00") - D("29.00"))

    def test_married_with_step2_box_checked_uses_zero_standard_withholding(self):
        r = employee_result(emp(filing_status="married", w4=W4Inputs(True, D(0), D(0), D(0), D(0))),
                            2026, no_tax_confirmed())
        # married, Step 2 box checked: Pub 15-T checkbox schedule (not the standard schedule), 52,000 annual
        self.assertEqual(r.income_tax, D("156.15"))

    def test_hourly_overtime_is_caller_rate_and_multiplier(self):
        r = employee_result(emp(salary=None, regular_hours=D("45"), hourly_rate=D("20")), 2026,
                            no_tax_confirmed())
        self.assertEqual(r.gross, D("950.00"))   # 40 x 20 + 5 x 20 x 1.5

    def test_extra_withholding_and_step3_credit_change_the_amount(self):
        w4 = W4Inputs(False, D("260"), D("0"), D("0"), D("10.00"))   # 260/26 = 10 credit, +10 extra
        r = employee_result(emp(w4=w4), 2026, no_tax_confirmed())
        self.assertEqual(r.income_tax, D("156.15") - D("10.00") + D("10.00"))

    def test_pretax_deduction_reduces_fica_and_income_wages(self):
        r = employee_result(emp(pretax=(("health", D("100.00")),)), 2026, no_tax_confirmed())
        self.assertEqual(r.ss_employee, D("117.80"))   # (2000 - 100) x 6.2%

    def test_social_security_stops_at_the_2026_wage_base(self):
        r = employee_result(emp(prior_ss=D("183500")), 2026, no_tax_confirmed())
        self.assertEqual(r.ss_employee, D("62.00"))    # only 1,000 left under 184,500

    def test_additional_medicare_applies_over_200000_employee_only(self):
        r = employee_result(emp(prior_medicare=D("199000")), 2026, no_tax_confirmed())
        self.assertEqual(r.additional_medicare, D("9.00"))   # 1,000 of this check above 200,000 x 0.9%
        self.assertFalse(hasattr(r, "additional_medicare_employer"))

    def test_missing_w4_step_inputs_refuse_to_compute_income_tax(self):
        with self.assertRaises(PayrollV1Error):
            employee_result(emp(w4=None), 2026, no_tax_confirmed())

    def test_head_of_household_uses_the_standard_schedule_with_8600_standard_withholding(self):
        r = employee_result(emp(filing_status="head_of_household"), 2026, no_tax_confirmed())
        self.assertEqual(r.income_tax, D("114.92"))  # 52,000 - 8,600 = 43,400 -> 2,988.00 annual / 26

    def test_head_of_household_with_step2_box_uses_the_checkbox_schedule(self):
        r = employee_result(emp(filing_status="head_of_household", w4=W4Inputs(True, D(0), D(0), D(0), D(0))),
                            2026, no_tax_confirmed())
        self.assertEqual(r.income_tax, D("201.31"))  # 52,000 -> 5,234.00 annual / 26


class StateRuleTests(unittest.TestCase):
    def test_unknown_state_refuses_the_run(self):
        with self.assertRaises(PayrollV1Error) as cm:
            employee_result(emp(state="XX"), 2026, no_tax_confirmed())
        self.assertIn("state income tax", str(cm.exception))

    def test_pay_run_form_filing_status_names_are_accepted(self):
        # The form says single, mfj, mfs or hoh; the tax tables use single, married, head_of_household.
        married = employee_result(emp(filing_status="mfj"), 2026, no_tax_confirmed())
        household = employee_result(emp(filing_status="hoh"), 2026, no_tax_confirmed())
        mfs = employee_result(emp(filing_status="mfs"), 2026, no_tax_confirmed())
        self.assertEqual(married.income_tax, D("76.15"))
        self.assertEqual(household.income_tax, D("114.92"))
        self.assertEqual(mfs.income_tax, D("156.15"))

    def test_no_tax_state_without_a_confirmed_primary_source_blocks_the_run(self):
        with self.assertRaises(PayrollV1Error) as cm:
            employee_result(emp(state="FL"), 2026, StateRules(confirmed={}))
        self.assertIn("not confirmed", str(cm.exception))

    def test_no_tax_state_with_confirmed_source_has_zero_state_withholding(self):
        r = employee_result(emp(state="FL"), 2026, StateRules())
        self.assertEqual(r.state_income_tax, D("0.00"))

    def test_confirmed_states_come_from_the_sourced_table(self):
        from aera.tax_rules import NO_WAGE_TAX_CONFIRMED_SOURCES, SOURCES, no_wage_tax_confirmations
        rules = StateRules()
        self.assertEqual(set(rules.confirmed), set(NO_WAGE_TAX_CONFIRMED_SOURCES))
        self.assertEqual(rules.confirmed, no_wage_tax_confirmations())
        for code, keys in NO_WAGE_TAX_CONFIRMED_SOURCES.items():
            url, read_on = rules.confirmed[code]
            self.assertEqual(url, SOURCES[keys[0]]["url"])
            self.assertEqual(read_on, SOURCES[keys[0]]["read_on"])

    def test_no_v1_no_wage_tax_state_is_left_unconfirmed(self):
        from aera.tax_rules import NO_WAGE_TAX_UNCONFIRMED
        from aera.payroll_v1 import NO_WAGE_INCOME_TAX_STATES
        self.assertEqual(NO_WAGE_TAX_UNCONFIRMED, ())
        self.assertEqual(StateRules().unconfirmed_states(), ())
        for code in NO_WAGE_INCOME_TAX_STATES:
            with self.subTest(state=code):
                r = employee_result(emp(state=code), 2026, StateRules())
                self.assertEqual(r.state_income_tax, D("0.00"))

    def test_five_previously_parked_states_now_run_with_zero_state_withholding(self):
        from aera.tax_rules import SOURCES, NO_WAGE_TAX_CONFIRMED_SOURCES
        for code in ("AK", "NH", "TN", "WA", "WY"):
            with self.subTest(state=code):
                r = employee_result(emp(state=code), 2026, StateRules())
                self.assertEqual(r.state_income_tax, D("0.00"))
                url, read_on = StateRules().confirmed[code]
                self.assertEqual(url, SOURCES[NO_WAGE_TAX_CONFIRMED_SOURCES[code][0]]["url"])
                self.assertEqual(read_on, "2026-12-21")

    def test_w4_step3_and_step4_adjustments_follow_worksheet_1a(self):
        # Synthetic: 52,000 annual (2,000 biweekly). Adjusted = 52000 + 1000 - (500 + 8600) = 43900.
        # Standard tax = 1240 + (43900 - 19900) * 0.12 = 4120.00; per period 4120/26 = 158.4615.
        # Step 3 credit 260/26 = 10 subtracted; Step 4(c) 10 added -> 158.46.
        w4 = W4Inputs(step2_box=False, step3=D("260"), step4a=D("1000"), step4b=D("500"), step4c=D("10"))
        r = employee_result(emp(w4=w4), 2026, StateRules())
        self.assertEqual(r.income_tax, D("158.46"))


class RunApprovalAndJournalTests(unittest.TestCase):
    def make_run(self):
        return run_payroll("RUN-1", date(2026, 1, 15), (emp(),), "prep.user", 2026, no_tax_confirmed())

    def test_preparer_cannot_approve_the_run_and_approver_must_be_named(self):
        run = self.make_run()
        with self.assertRaises(PayrollV1Error):
            approve_run(run, "prep.user")
        self.assertEqual(approve_run(run, "approver.user").status, "approved")

    def test_run_journal_balances_and_is_marked_pending_native_not_posted(self):
        approved = approve_run(self.make_run(), "approver.user")
        result = journal_for_run(approved, ACCOUNTS)
        self.assertTrue(result.balanced)
        self.assertEqual(result.posting_status, "pending native")
        self.assertEqual(sum(a for _, a in result.lines), D("0"))

    def test_unapproved_run_has_no_journal(self):
        with self.assertRaises(PayrollV1Error):
            journal_for_run(self.make_run(), ACCOUNTS)


if __name__ == "__main__":
    unittest.main()
