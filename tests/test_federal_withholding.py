"""Federal income tax withholding, Pub. 15-T (2026) Worksheet 1A (M16.01).

Every expected amount below is worked out by hand from the 2026 Annual
Percentage Method tables (Publication 15-T (2026), page 12, retrieved
2026-12-17 from irs.gov), not by the code under test.
"""
from datetime import date
from decimal import Decimal
import unittest

from aera.federal_withholding import (PUB_15T_2026, FormW4, WithholdingError,
                                      federal_income_tax_withholding)


def withhold(wages, frequency, w4, paid=date(2026, 6, 5)):
    return federal_income_tax_withholding(taxable_wages=wages, pay_frequency=frequency,
                                          w4=w4, pay_date=paid)


class FederalWithholdingTests(unittest.TestCase):
    def test_each_table_row_follows_from_the_row_before(self):
        # Column C of each row should equal the previous row's C plus the previous
        # rate times the width of the previous bracket. The IRS rounds some rows
        # to whole dollars, so allow up to $1; a typo in a figure would break this.
        for table_name, tables in PUB_15T_2026["tables"].items():
            for status, rows in tables.items():
                previous = None
                for at_least, base, percent in rows:
                    at_least, base, percent = Decimal(at_least), Decimal(base), Decimal(percent)
                    if previous is not None:
                        expected = previous[1] + (at_least - previous[0]) * previous[2] / 100
                        with self.subTest(table=table_name, status=status, row=str(at_least)):
                            self.assertLessEqual(abs(expected - base), Decimal("1"))
                            self.assertGreater(at_least, previous[0])
                    previous = (at_least, base, percent)

    def test_single_biweekly_standard(self):
        # 2,000 x 26 = 52,000; less 8,600 = 43,400. Single standard row 19,900:
        # 1,240 + (43,400 - 19,900) x 12% = 4,060. 4,060 / 26 = 156.1538 -> 156.15.
        result = withhold("2000.00", "biweekly", FormW4(2024, "single_or_separate"))
        self.assertEqual(result["withholding"], "156.15")
        self.assertEqual(result["lines"]["1i"], "43400.00")
        self.assertEqual(result["lines"]["2g"], "4060.00")
        self.assertEqual(result["source_id"], "irs-pub-15-t-2026")

    def test_married_monthly_with_step2_box_credits_and_extra(self):
        # 10,000 x 12 = 120,000; Step 2 checked so line 1g is 0. Checkbox married row
        # 66,500: 5,800 + 53,500 x 22% = 17,570; / 12 = 1,464.17. Credits 2,000 / 12 =
        # 166.67; 1,464.17 - 166.67 = 1,297.50; plus 50 extra = 1,347.50.
        result = withhold("10000.00", "monthly", FormW4(
            2025, "married_jointly", step2_checked=True, dependents_credit="2000.00",
            extra_withholding="50.00"))
        self.assertEqual(result["table"], "step2_checkbox")
        self.assertEqual((result["lines"]["2h"], result["lines"]["3b"], result["lines"]["3c"]),
                         ("1464.17", "166.67", "1297.50"))
        self.assertEqual(result["withholding"], "1347.50")

    def test_head_of_household_with_other_income_and_deductions(self):
        # 5,000 x 24 = 120,000; plus 1,200 other income = 121,200; less 3,000
        # deductions and 8,600 = 109,600. HOH row 83,000: 7,740 + 26,600 x 22% =
        # 13,592; / 24 = 566.333 -> 566.33.
        result = withhold("5000.00", "semimonthly", FormW4(
            2026, "head_of_household", other_income="1200.00", deductions="3000.00"))
        self.assertEqual(result["lines"]["1h"], "11600.00")
        self.assertEqual(result["withholding"], "566.33")

    def test_older_form_uses_allowances(self):
        # 300 x 52 = 15,600; one allowance 4,300 leaves 11,300. Single standard row
        # 7,500: 3,800 x 10% = 380; / 52 = 7.3077 -> 7.31.
        result = withhold("300.00", "weekly", FormW4(2019, "single_or_separate", allowances=1))
        self.assertEqual(result["lines"]["1l"], "11300.00")
        self.assertEqual(result["withholding"], "7.31")

    def test_low_and_top_bracket_wages(self):
        # 150 x 52 = 7,800, less 8,600 leaves nothing to withhold.
        self.assertEqual(withhold("150.00", "weekly", FormW4(2023, "single_or_separate"))["withholding"],
                         "0.00")
        # 20,000 x 52 = 1,040,000, less 12,900 = 1,027,100. Married top row 788,000:
        # 206,583.50 + 239,100 x 37% = 295,050.50; / 52 = 5,674.048 -> 5,674.05.
        self.assertEqual(withhold("20000.00", "weekly", FormW4(2022, "married_jointly"))["withholding"],
                         "5674.05")
        # Credits larger than the tax leave zero, and the extra amount still applies.
        result = withhold("1000.00", "biweekly", FormW4(2024, "single_or_separate",
                                                        dependents_credit="4000.00",
                                                        extra_withholding="25.00"))
        self.assertEqual((result["lines"]["3c"], result["withholding"]), ("0.00", "25.00"))

    def test_unsupported_inputs_are_refused(self):
        cases = {
            "paid in 2027": dict(wages="100.00", frequency="weekly", w4=FormW4(2024, "single_or_separate"),
                                 paid=date(2027, 1, 8)),
            "claims exempt": dict(wages="100.00", frequency="weekly",
                                  w4=FormW4(2024, "single_or_separate", claims_exempt=True)),
            "nonresident alien": dict(wages="100.00", frequency="weekly",
                                      w4=FormW4(2024, "single_or_separate", nonresident_alien=True)),
            "old form head of household": dict(wages="100.00", frequency="weekly",
                                               w4=FormW4(2018, "head_of_household", allowances=0)),
            "old form missing allowances": dict(wages="100.00", frequency="weekly",
                                                w4=FormW4(2018, "single_or_separate")),
            "new form with allowances": dict(wages="100.00", frequency="weekly",
                                             w4=FormW4(2021, "single_or_separate", allowances=2)),
            "unknown frequency": dict(wages="100.00", frequency="fortnightly",
                                      w4=FormW4(2024, "single_or_separate")),
            "sub-cent wages": dict(wages="100.005", frequency="weekly", w4=FormW4(2024, "single_or_separate")),
            "negative wages": dict(wages="-1.00", frequency="weekly", w4=FormW4(2024, "single_or_separate")),
            "float wages": dict(wages=100.0, frequency="weekly", w4=FormW4(2024, "single_or_separate")),
            "unknown status": dict(wages="100.00", frequency="weekly", w4=FormW4(2024, "widowed")),
        }
        for name, case in cases.items():
            with self.subTest(name), self.assertRaises(WithholdingError):
                withhold(case["wages"], case["frequency"], case["w4"], case.get("paid", date(2026, 6, 5)))


    def test_payroll_run_uses_the_computed_withholding_and_keeps_its_source(self):
        from aera.payroll import PayrollCalculator, PayrollError, PayrollTaxRuleBook
        calculator = PayrollCalculator()
        # Gross 2,100 with a 100 pre-tax health deduction leaves 2,000 federal taxable
        # wages: 156.15 as in the single biweekly case. Net = 2,100 - 156.15 = 1,943.85.
        result = calculator.calculate_with_tax_rules(
            employee_id="emp-1", pay_date=date(2026, 6, 5), gross="2100.00", rule_id="rules-2026",
            tax_rules=PayrollTaxRuleBook(), federal_income_tax={
                "label": "federal_income_tax", "w4": FormW4(2024, "single_or_separate"),
                "pay_frequency": "biweekly", "taxable_wages": "2000.00"})
        self.assertEqual(dict(result.deductions), {"federal_income_tax": "156.15"})
        self.assertEqual(result.net, "1943.85")
        self.assertEqual(dict(result.tax_source_ids), {"federal_income_tax": "irs-pub-15-t-2026"})
        with self.assertRaisesRegex(PayrollError, "cannot exceed gross"):
            calculator.calculate_with_tax_rules(
                employee_id="emp-1", pay_date=date(2026, 6, 5), gross="100.00", rule_id="rules-2026",
                tax_rules=PayrollTaxRuleBook(), federal_income_tax={
                    "label": "fit", "w4": FormW4(2024, "single_or_separate"),
                    "pay_frequency": "biweekly", "taxable_wages": "2000.00"})
        # The withholding label can't reuse an employer liability's label either.
        rules = PayrollTaxRuleBook()
        rules.register(kind="futa", jurisdiction="US", version="2026", rate_percent="0.6",
                       effective_on=date(2026, 1, 1), source_id="irs-futa-2026")
        with self.assertRaisesRegex(PayrollError, "own unique deduction label"):
            calculator.calculate_with_tax_rules(
                employee_id="emp-1", pay_date=date(2026, 6, 5), gross="2100.00", rule_id="rules-2026",
                tax_rules=rules, employer=(("fit", "futa", "US"),), federal_income_tax={
                    "label": "fit", "w4": FormW4(2024, "single_or_separate"),
                    "pay_frequency": "biweekly", "taxable_wages": "2000.00"})
        with self.assertRaisesRegex(PayrollError, "No sourced withholding tables"):
            calculator.calculate_with_tax_rules(
                employee_id="emp-1", pay_date=date(2027, 1, 8), gross="2000.00", rule_id="rules-2026",
                tax_rules=PayrollTaxRuleBook(), federal_income_tax={
                    "label": "fit", "w4": FormW4(2024, "single_or_separate"),
                    "pay_frequency": "biweekly", "taxable_wages": "2000.00"})

if __name__ == "__main__":
    unittest.main()
