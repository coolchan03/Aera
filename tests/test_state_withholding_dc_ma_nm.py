"""District of Columbia, Massachusetts and New Mexico 2026 withholding.

Sources read 2026-12-28:
- DC: OTR individual income tax rates (tax years beginning after 12/31/2021); OTR Tax Notice 2022-08
  (use the rate schedule and the federal allowance amount); IRS Publication 15-T (2026), allowance
  $4,300. D.C. Code 47-1812.08(b)(1A) allows no standard deduction allowance. OTR publishes no
  current wage-withholding table, so this follows the notice and annualized rate schedule.
- MA: DOR Circular M, Rev. 12/25, "Income Tax Withholding Tables at 5.0% Effective January 1,
  2026", percentage method pages 12-13.
- NM: TRD FYI-104, Rev. 11/2025, effective January 1, 2026, percentage-method Tables 1-8,
  pages 5-8. The official worked example is married, weekly $1,000 plus $20 extra = $41.80.
"""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import payroll_v1 as p
from aera.state_withholding import SUPPORTED, StateWithholdingError, withholding

TEN = ("AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY",
       "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND",
       "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC")
W4 = p.W4Inputs(False, D("0"), D("0"), D("0"), D("0"))


def employee(state, salary, *, filing_status="single", periods=52, allowances=None, **changes):
    return p.EmployeeInput("E-1", "Synthetic Employee", state, filing_status, periods, None, D("0"), None,
                           D(salary), D("40"), D("1.5"), W4, state_allowances=allowances, **changes)


class DistrictOfColumbiaTests(unittest.TestCase):
    def test_annualized_rate_schedule_and_allowance(self):
        # $1,000 weekly = $52,000. Zero allowances: $3,500 + 8.5% x ($52,000 - $60,000 is not reached):
        # $52,000 - $40,000 = $12,000 x 6.5% + $2,200 = $2,980; / 52 = $57.31.
        self.assertEqual(withholding("DC", D("1000"), 52, {}), D("57.31"))
        # One $4,300 allowance: $52,000 - $4,300 = $47,700; $2,200 + 6.5% x $7,700 = $2,700.50;
        # / 52 = $51.93.
        self.assertEqual(withholding("DC", D("1000"), 52, {"exemptions": 1}), D("51.93"))
        # Two allowances: $52,000 - $8,600 = $43,400; $2,200 + 6.5% x $3,400 = $2,421; / 52 = $46.56.
        self.assertEqual(withholding("DC", D("1000"), 52, {"exemptions": 2}), D("46.56"))

    def test_additional_withholding(self):
        self.assertEqual(withholding("DC", D("1000"), 52, {"additional": "10"}), D("67.31"))

    def test_top_bracket(self):
        # $30,000 weekly = $1,560,000. $91,525 + 10.75% x $560,000 = $151,725; / 52 = $2,917.79.
        self.assertEqual(withholding("DC", D("30000"), 52, {}), D("2917.79"))

    def test_filing_status_does_not_change_the_dc_rate_schedule(self):
        self.assertEqual(withholding("DC", D("1000"), 52, {}, "mfj"), D("57.31"))
        self.assertEqual(withholding("DC", D("1000"), 52, {}, "hoh"), D("57.31"))

    def test_invalid_allowances_are_refused(self):
        with self.assertRaises(StateWithholdingError):
            withholding("DC", D("1000"), 52, {"exemptions": -1})


class MassachusettsTests(unittest.TestCase):
    def test_weekly_percentage_method_exemption_factors(self):
        # 0 exemptions, $800: 800 x 5% = $40.00.
        self.assertEqual(withholding("MA", D("800"), 52, {}), D("40.00"))
        # 1 exemption: (800 - 85) x 5% = $35.75.
        self.assertEqual(withholding("MA", D("800"), 52, {"exemptions": 1}), D("35.75"))
        # More than 1 exemption uses each x count + base: 19 x 2 + 66 = 104; (800 - 104) x 5% = $34.80.
        self.assertEqual(withholding("MA", D("800"), 52, {"exemptions": 2}), D("34.80"))

    def test_biweekly_26_and_27_periods(self):
        # Biweekly factor for 1 exemption is $169 under both 26 and 27 pay periods in the year.
        self.assertEqual(withholding("MA", D("1000"), 26, {"exemptions": 1}), D("41.55"))
        self.assertEqual(withholding("MA", D("1000"), 27, {"exemptions": 1}), D("41.55"))

    def test_semimonthly_and_monthly_factors(self):
        # Semimonthly 1 exemption factor $183: (1000 - 183) x 5% = $40.85.
        self.assertEqual(withholding("MA", D("1000"), 24, {"exemptions": 1}), D("40.85"))
        # Monthly 1 exemption factor $367: (2000 - 367) x 5% = $81.65.
        self.assertEqual(withholding("MA", D("2000"), 12, {"exemptions": 1}), D("81.65"))

    def test_fica_and_retirement_deduction_and_annual_cap(self):
        # Weekly $800, no exemptions, $61.20 FICA: (800 - 61.20) x 5% = $36.94.
        self.assertEqual(withholding("MA", D("800"), 52, {}, fica=D("61.20")), D("36.94"))
        # $1,950 already subtracted this year leaves $50 of the $2,000 cap: (800 - 50) x 5% = $37.50.
        self.assertEqual(withholding("MA", D("800"), 52, {}, fica=D("61.20"), deductions_ytd=D("1950")), D("37.50"))
        # Once $2,000 is reached, no further deduction is subtracted.
        self.assertEqual(withholding("MA", D("800"), 52, {}, fica=D("61.20"), deductions_ytd=D("2000")), D("40.00"))
        # FICA and retirement share the same cap; only the unused $50 is subtracted.
        self.assertEqual(withholding("MA", D("800"), 52, {}, fica=D("50"), retirement=D("50"),
                                     deductions_ytd=D("1950")), D("37.50"))

    def test_head_of_household_and_blind_reductions(self):
        # Weekly $800, no exemptions, $61.20 FICA = $36.94; HOH subtracts $2.31 -> $34.63.
        self.assertEqual(withholding("MA", D("800"), 52, {}, "hoh", fica=D("61.20")), D("34.63"))
        # Equivalently with the long filing status name.
        self.assertEqual(withholding("MA", D("800"), 52, {}, "head_of_household", fica=D("61.20")), D("34.63"))
        # Two blind exemptions subtract 2 x $2.12 -> $32.70.
        self.assertEqual(withholding("MA", D("800"), 52, {"blind": 2}, fica=D("61.20")), D("32.70"))
        # Both reductions: 36.94 - 2.31 - 2.12 = 32.51.
        self.assertEqual(withholding("MA", D("800"), 52, {"blind": 1}, "hoh", fica=D("61.20")), D("32.51"))

    def test_low_wage_no_withholding_floor_needs_one_or_more_exemptions(self):
        # With one or more exemptions, wages below $154 a week: no withholding.
        self.assertEqual(withholding("MA", D("153.99"), 52, {"exemptions": 1}), D("0.00"))
        # At the floor the normal formula applies: (154 - 85) x 5% = $3.45.
        self.assertEqual(withholding("MA", D("154"), 52, {"exemptions": 1}), D("3.45"))
        # With zero exemptions there is no low-wage floor: $100 x 5% = $5.00.
        self.assertEqual(withholding("MA", D("100"), 52, {}), D("5.00"))

    def test_surtax_rate_above_the_threshold(self):
        # $25,000 weekly = $1,300,000. $1,107,750 x 5% + $192,250 x 9% = $72,690; / 52 = $1,397.88.
        self.assertEqual(withholding("MA", D("25000"), 52, {}), D("1397.88"))

    def test_invalid_certificate_or_frequency_is_refused(self):
        for answers, kwargs in (({"blind": 3}, {}), ({"exemptions": -1}, {}), ({}, {"fica": D("-1")}),
                                ({}, {"deductions_ytd": D("-1")})):
            with self.assertRaises(StateWithholdingError, msg=str((answers, kwargs))):
                withholding("MA", D("800"), 52, answers, **kwargs)
        with self.assertRaises(StateWithholdingError):
            withholding("MA", D("800"), 13, {})


class NewMexicoTests(unittest.TestCase):
    def test_official_worked_example(self):
        # FYI-104 page 3: married, weekly $1,000, additional $20 -> $21.80 + $20.00 = $41.80.
        self.assertEqual(withholding("NM", D("1000"), 52, {"additional": "20"}, "mfj"), D("41.80"))
        self.assertEqual(withholding("NM", D("1000"), 52, {}, "married"), D("21.80"))

    def test_weekly_columns(self):
        # Single weekly $1,000: $22.41 + 4.7% x ($1,000 - $799) = $31.857 -> $31.86.
        self.assertEqual(withholding("NM", D("1000"), 52, {}), D("31.86"))
        # Head of household weekly $1,000: $12.77 + 4.3% x ($1,000 - $713) = $25.111 -> $25.11.
        self.assertEqual(withholding("NM", D("1000"), 52, {}, "hoh"), D("25.11"))
        self.assertEqual(withholding("NM", D("1000"), 52, {}, "head_of_household"), D("25.11"))

    def test_zero_bands(self):
        self.assertEqual(withholding("NM", D("155"), 52, {}), D("0.00"))
        self.assertEqual(withholding("NM", D("310"), 52, {}, "mfj"), D("0.00"))
        self.assertEqual(withholding("NM", D("232"), 52, {}, "hoh"), D("0.00"))

    def test_other_pay_frequencies(self):
        # Biweekly single $2,000: $44.83 + 4.7% x ($2,000 - $1,598) = $63.724 -> $63.72.
        self.assertEqual(withholding("NM", D("2000"), 26, {}), D("63.72"))
        # Semimonthly single $3,000: $81.85 + 4.7% x ($3,000 - $2,440) = $108.17.
        self.assertEqual(withholding("NM", D("3000"), 24, {}), D("108.17"))
        # Monthly single $5,000: $163.71 + 4.7% x ($5,000 - $4,879) = $169.397 -> $169.40.
        self.assertEqual(withholding("NM", D("5000"), 12, {}), D("169.40"))
        # Daily single $100: $1.67 + 4.3% x ($100 - $94.40) = $1.9108 -> $1.91.
        self.assertEqual(withholding("NM", D("100"), 260, {}), D("1.91"))
        # Daily single $90: $1.18 + 3.2% x ($90 - $79) = $1.532 -> $1.53.
        self.assertEqual(withholding("NM", D("90"), 260, {}), D("1.53"))
        # Annual single $100,000: $2,716.50 + 4.9% x ($100,000 - $74,550) = $3,963.55.
        self.assertEqual(withholding("NM", D("100000"), 1, {}), D("3963.55"))

    def test_top_bracket(self):
        # Weekly single $5,000: $187.46 + 5.9% x ($5,000 - $4,193) = $235.073 -> $235.07.
        self.assertEqual(withholding("NM", D("5000"), 52, {}), D("235.07"))

    def test_unsupported_frequency_and_bad_amount_are_refused(self):
        with self.assertRaises(StateWithholdingError):
            withholding("NM", D("1000"), 13, {})
        with self.assertRaises(StateWithholdingError):
            withholding("NM", D("1000"), 52, {"additional": "-1"})


class PayRunIntegrationTests(unittest.TestCase):
    def test_all_fifty_states_and_dc_are_covered(self):
        covered = set(SUPPORTED) | set(p.NO_WAGE_INCOME_TAX_STATES)
        self.assertEqual(len(SUPPORTED), 42)
        self.assertEqual(len(p.NO_WAGE_INCOME_TAX_STATES), 9)
        self.assertEqual(covered, set(TEN))
        self.assertFalse(set(SUPPORTED) & set(p.NO_WAGE_INCOME_TAX_STATES))

    def test_massachusetts_pay_run_uses_fica_cap(self):
        # Weekly $800, no exemptions: employee FICA is $49.60 + $11.60 = $61.20 -> state $36.94.
        result = p.employee_result(employee("MA", "800", allowances={"exemptions": 0}), 2026, p.StateRules(),
                                   date(2026, 3, 6))
        self.assertEqual((result.ss_employee, result.medicare_employee), (D("49.60"), D("11.60")))
        self.assertEqual(result.state_income_tax, D("36.94"))
        self.assertEqual(result.net_pay, D("800") - result.income_tax - D("61.20") - D("36.94"))

        # $1,950 already applied to the cap leaves $50; state becomes $37.50.
        capped = p.employee_result(employee("MA", "800", allowances={"exemptions": 0},
                                             state_deductions_ytd=D("1950")), 2026, p.StateRules(), date(2026, 3, 6))
        self.assertEqual(capped.state_income_tax, D("37.50"))

        # A 401(k) deferral lowers MA wages but must not be subtracted twice; FICA still applies to it.
        deferred = p.employee_result(employee("MA", "800", allowances={"exemptions": 0}, retirement=D("100")),
                                     2026, p.StateRules(), date(2026, 3, 6))
        self.assertEqual(deferred.state_income_tax, D("31.94"))

    def test_massachusetts_low_wage_and_bad_ytd(self):
        low = p.employee_result(employee("MA", "100", allowances={"exemptions": 1}), 2026, p.StateRules(),
                                date(2026, 3, 6))
        self.assertEqual(low.state_income_tax, D("0.00"))
        with self.assertRaises(p.PayrollV1Error):
            p.employee_result(employee("MA", "800", state_deductions_ytd=D("-1")), 2026, p.StateRules(),
                              date(2026, 3, 6))

    def test_dc_pay_run(self):
        result = p.employee_result(employee("DC", "1000", allowances={"exemptions": 1}), 2026, p.StateRules(),
                                   date(2026, 3, 6))
        self.assertEqual(result.state_income_tax, D("51.93"))

    def test_new_mexico_pay_run_and_filing_status_aliases(self):
        result = p.employee_result(employee("NM", "1000", filing_status="mfj",
                                             allowances={"additional": "20"}), 2026, p.StateRules(),
                                   date(2026, 3, 6))
        self.assertEqual(result.state_income_tax, D("41.80"))
        household = p.employee_result(employee("NM", "1000", filing_status="hoh"), 2026, p.StateRules(),
                                      date(2026, 3, 6))
        self.assertEqual(household.state_income_tax, D("25.11"))
