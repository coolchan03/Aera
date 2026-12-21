"""2026 state income-tax withholding from official state sources (synthetic wages only)."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import state_withholding as sw
from aera.payroll_v1 import (EmployeeInput, PayrollV1Error, StateRules, W4Inputs, approve_run,
                             employee_result, journal_for_run, run_payroll)

W4 = W4Inputs(False, D("0"), D("0"), D("0"), D("0"))


def emp(**changes):
    base = dict(employee_id="E-1", name="Synthetic Employee", state="PA", filing_status="single",
                pay_periods=26, regular_hours=None, overtime_hours=D("0"), hourly_rate=None,
                salary=D("2000.00"), overtime_threshold=D("40"), overtime_multiplier=D("1.5"),
                w4=W4, pretax=(), posttax=(), prior_ss=D("0"), prior_medicare=D("0"),
                prior_futa=D("0"))
    base.update(changes)
    return EmployeeInput(**base)


class RuleTableTests(unittest.TestCase):
    def test_every_rule_has_an_official_source_and_checked_date(self):
        self.assertEqual(sw.SUPPORTED_STATES, ("CO", "ID", "IL", "KY", "LA", "MI", "MS", "NC", "PA"))
        for rule in sw.references():
            with self.subTest(state=rule.state):
                self.assertEqual(rule.year, 2026)
                self.assertEqual(rule.read_on, "2026-12-20")
                self.assertTrue(rule.source_url.startswith("https://"))
                self.assertIn(rule.state.lower(), rule.source_url.lower())
                self.assertIn(rule.source_url.split('/')[2].split('.')[0], rule.source_url.lower())
                self.assertIn(rule.name, sw.describe(rule.state))
                self.assertGreater(rule.rate, 0)

    def test_unknown_or_unsourced_state_refuses(self):
        for code in ("CA", "NY", "TX", "", None, 5, "ZZ"):
            with self.subTest(state=code):
                with self.assertRaises(sw.StateWithholdingError) as cm:
                    sw.withholding(code, D("2000"), 26)
                self.assertIn("not sourced", str(cm.exception))

    def test_wrong_year_refuses(self):
        with self.assertRaises(sw.StateWithholdingError):
            sw.withholding("PA", D("2000"), 26, year=2027)

    def test_bad_inputs_refuse(self):
        bad = [
            dict(wages=D("-1")), dict(wages=D("NaN")), dict(wages="x"), dict(pay_periods=0),
            dict(pay_periods=True), dict(allowances=-1), dict(line2_allowances=-1),
            dict(filing_status="nope"),
        ]
        for changes in bad:
            with self.subTest(changes=changes):
                args = dict(state="PA", wages=D("2000"), pay_periods=26)
                args.update(changes)
                with self.assertRaises(sw.StateWithholdingError):
                    sw.withholding(**args)


class ArithmeticTests(unittest.TestCase):
    def test_pennsylvania_is_flat_3_07_percent_of_compensation(self):
        self.assertEqual(sw.withholding("PA", D("2000.00"), 26), D("61.40"))
        self.assertEqual(sw.withholding("PA", D("1000.00"), 26, filing_status="married"), D("30.70"))
        with self.assertRaises(sw.StateWithholdingError):
            sw.withholding("PA", D("2000"), 26, allowances=1)

    def test_kentucky_subtracts_the_3360_standard_deduction(self):
        # 52,000 annual - 3,360 = 48,640 x 3.5% = 1,702.40 / 26 = 65.4769 -> 65.48
        self.assertEqual(sw.withholding("KY", D("2000.00"), 26), D("65.48"))
        # Below the deduction: zero.
        self.assertEqual(sw.withholding("KY", D("100.00"), 26), D("0.00"))
        with self.assertRaises(sw.StateWithholdingError):
            sw.withholding("KY", D("2000"), 26, allowances=1)

    def test_illinois_subtracts_2925_per_line1_and_1000_per_line2_allowance(self):
        # per-period allowance 2,925 / 26 = 112.50; 1,887.50 x 4.95% = 93.43125 -> 93.43
        self.assertEqual(sw.withholding("IL", D("2000.00"), 26, allowances=1), D("93.43"))
        # line 1 + line 2: (2,925 + 1,000) / 26 = 150.9615; 1,849.0385 x 4.95% = 91.5274 -> 91.53
        self.assertEqual(sw.withholding("IL", D("2000.00"), 26, allowances=1, line2_allowances=1),
                         D("91.53"))
        # Wages below the allowance give zero, never a negative withholding.
        self.assertEqual(sw.withholding("IL", D("50.00"), 26, allowances=1), D("0.00"))

    def test_north_carolina_standard_deduction_allowances_and_whole_dollar_rounding(self):
        # single: 52,000 - 12,750 = 39,250 x 4.09% = 1,605.325 / 26 = 61.743 -> 62
        self.assertEqual(sw.withholding("NC", D("2000.00"), 26, "single"), D("62"))
        # head of household: 52,000 - 19,125 = 32,875 x 4.09% / 26 = 51.71 -> 52
        self.assertEqual(sw.withholding("NC", D("2000.00"), 26, "head_of_household"), D("52"))
        # one allowance: 39,250 - 2,500 = 36,750 x 4.09% / 26 = 57.81 -> 58
        self.assertEqual(sw.withholding("NC", D("2000.00"), 26, "single", allowances=1), D("58"))

    def test_colorado_uses_filing_status_deduction_and_4_40_percent(self):
        # single: 52,000 - 5,500 = 46,500 x 4.40% / 26 = 78.6923 -> 78.69
        self.assertEqual(sw.withholding("CO", D("2000.00"), 26, "single"), D("78.69"))
        # married: 52,000 - 11,000 = 41,000 x 4.40% / 26 = 69.3846 -> 69.38
        self.assertEqual(sw.withholding("CO", D("2000.00"), 26, "married"), D("69.38"))
        self.assertEqual(sw.withholding("CO", D("2000.00"), 26, "head_of_household"), D("78.69"))
        self.assertEqual(sw.withholding("CO", D("200.00"), 26), D("0.00"))
        with self.assertRaises(sw.StateWithholdingError):
            sw.withholding("CO", D("2000"), 26, allowances=1)

    def test_idaho_uses_standard_deduction_and_whole_dollar_rounding(self):
        # single: 52,000 - 16,100 = 35,900 x 5.3% / 26 = 73.18 -> 73
        self.assertEqual(sw.withholding("ID", D("2000.00"), 26, "single"), D("73"))
        # married: 52,000 - 32,200 = 19,800 x 5.3% / 26 = 40.3615 -> 40
        self.assertEqual(sw.withholding("ID", D("2000.00"), 26, "married"), D("40"))
        self.assertEqual(sw.withholding("ID", D("600.00"), 26, "single"), D("0"))

    def test_louisiana_uses_standard_deduction_and_3_09_percent(self):
        # single: 52,000 - 12,875 = 39,125 x 3.09% / 26 = 46.4986 -> 46.50
        self.assertEqual(sw.withholding("LA", D("2000.00"), 26, "single"), D("46.50"))
        # married: 52,000 - 25,750 = 26,250 x 3.09% / 26 = 31.1990 -> 31.20
        self.assertEqual(sw.withholding("LA", D("2000.00"), 26, "married"), D("31.20"))
        self.assertEqual(sw.withholding("LA", D("2000.00"), 26, "head_of_household"), D("31.20"))
        self.assertEqual(sw.withholding("LA", D("400.00"), 26), D("0.00"))
        with self.assertRaises(sw.StateWithholdingError):
            sw.withholding("LA", D("2000"), 26, allowances=1)

    def test_michigan_uses_4_25_percent_after_5900_per_exemption(self):
        # no exemption: 2,000 x 4.25% = 85.00
        self.assertEqual(sw.withholding("MI", D("2000.00"), 26), D("85.00"))
        # one exemption: 5,900 / 26 = 226.9231; (2,000 - 226.9231) x 4.25% = 75.3558 -> 75.36
        self.assertEqual(sw.withholding("MI", D("2000.00"), 26, allowances=1), D("75.36"))
        self.assertEqual(sw.withholding("MI", D("50.00"), 26, allowances=3), D("0.00"))
        with self.assertRaises(sw.StateWithholdingError):
            sw.withholding("MI", D("2000"), 26, line2_allowances=1)

    def test_mississippi_exemptions_deductions_and_zero_band(self):
        # single: 52,000 - 2,300 - 6,000 = 43,700; over 10,000 = 33,700 x 4% / 26 = 51.846 -> 51.85
        self.assertEqual(sw.withholding("MS", D("2000.00"), 26, "single"), D("51.85"))
        # married: 52,000 - 4,600 - 12,000 = 35,400; over 10,000 = 25,400 x 4% / 26 = 39.0769 -> 39.08
        self.assertEqual(sw.withholding("MS", D("2000.00"), 26, "married"), D("39.08"))
        # head of household: 52,000 - 3,400 - 9,500 = 39,100; over 10,000 = 29,100 x 4% / 26 = 44.77
        self.assertEqual(sw.withholding("MS", D("2000.00"), 26, "head_of_household"), D("44.77"))
        # Low annual wages: under the zero-rate band and exemptions -> zero.
        self.assertEqual(sw.withholding("MS", D("500.00"), 26, "single"), D("0.00"))
        with self.assertRaises(sw.StateWithholdingError):
            sw.withholding("MS", D("2000"), 26, allowances=1)


class PayrollIntegrationTests(unittest.TestCase):
    def test_state_withholding_reduces_net_pay_and_flows_to_the_journal(self):
        result = employee_result(emp(state="PA"), 2026, StateRules())
        self.assertEqual(result.state_income_tax, D("61.40"))
        self.assertEqual(result.net_pay, D("2000.00") - result.income_tax - result.ss_employee
                         - result.medicare_employee - D("61.40"))
        run = approve_run(run_payroll("RUN-PA", date(2026, 2, 15), (emp(state="PA"),),
                                      "preparer", 2026, StateRules()), "approver")
        accounts = {k: k for k in ("wages", "employer_tax", "withholding", "fica", "futa",
                                   "deductions", "net_pay")}
        journal = journal_for_run(run, accounts)
        self.assertTrue(journal.balanced)
        lines = dict(journal.lines)
        self.assertEqual(lines["withholding"], -(result.income_tax + D("61.40")))
        self.assertEqual(lines["net_pay"], -result.net_pay)

    def test_illinois_uses_employee_state_allowances(self):
        result = employee_result(emp(state="IL", state_allowances=1), 2026, StateRules())
        self.assertEqual(result.state_income_tax, D("93.43"))
        result2 = employee_result(emp(state="IL", state_allowances=1, state_line2_allowances=1),
                                  2026, StateRules())
        self.assertEqual(result2.state_income_tax, D("91.53"))

    def test_state_withholding_applies_to_pretax_reduced_wages(self):
        result = employee_result(emp(state="PA", pretax=(("health", D("100.00")),)), 2026, StateRules())
        self.assertEqual(result.state_income_tax, D("58.33"))  # 1,900 x 3.07%

    def test_unsourced_state_still_refuses(self):
        with self.assertRaises(PayrollV1Error) as cm:
            employee_result(emp(state="CA"), 2026, StateRules())
        self.assertIn("state income tax", str(cm.exception))
        self.assertIn("CO, ID, IL, KY, LA, MI, MS, NC, PA", str(cm.exception))

    def test_no_wage_tax_states_are_unchanged(self):
        for code in ("AK", "FL", "NV", "NH", "SD", "TN", "TX", "WA", "WY"):
            with self.subTest(state=code):
                self.assertEqual(employee_result(emp(state=code), 2026, StateRules()).state_income_tax,
                                 D("0.00"))
