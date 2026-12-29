"""State income tax withholding, checked against each state's own worked example."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import payroll_v1 as p
from aera.state_withholding import StateWithholdingError, withholding


class IllinoisTests(unittest.TestCase):
    def test_the_booklet_example(self):
        self.assertEqual(withholding("IL", D("800.00"), 52, {"line1": 2, "line2": 2}), D("32.13"))

    def test_an_additional_amount_and_exemptions_above_wages(self):
        self.assertEqual(withholding("IL", D("800.00"), 52, {"line1": 2, "line2": 2, "additional": "10"}), D("42.13"))
        self.assertEqual(withholding("IL", D("100.00"), 52, {"line1": 3}), D("0.00"))

    def test_certificate_answers_are_required_and_validated(self):
        for answers in (None, {"line1": -1}, {"line1": "two"}):
            with self.assertRaises(StateWithholdingError):
                withholding("IL", D("800"), 52, answers)

    def run_il(self, allowances):
        z = D("0")
        person = p.EmployeeInput("E", "Test", "IL", "single", 52, None, z, None, D("800"), D("40"), D("1.5"),
                                 p.W4Inputs(False, z, z, z, z), state_allowances=allowances)
        return p.run_payroll("R", date(2026, 3, 6), [person], "preparer", 2026, p.StateRules())

    def test_a_pay_run_withholds_and_nets_it(self):
        result = self.run_il({"line1": 2, "line2": 2}).results[0]
        self.assertEqual(result.state_income_tax, D("32.13"))
        self.assertEqual(result.net_pay, D("800") - result.income_tax - result.ss_employee
                         - result.medicare_employee - D("32.13"))

    def test_without_the_certificate_the_run_is_refused(self):
        with self.assertRaises(p.PayrollV1Error):
            self.run_il(None)

    def test_other_states_stay_refused(self):
        with self.assertRaises(StateWithholdingError):
            withholding("MA", D("800"), 52, {})


class FlatRateStateTests(unittest.TestCase):
    def test_delaware_annualized_method(self):
        # Weekly 1,000 single, one exemption: 52,000 - 3,250 = 48,750; 1,001 + 5.55% x 23,750 = 2,319.125;
        # less the 110 credit = 2,209.125; / 52 = 42.48.
        self.assertEqual(withholding("DE", D("1000.00"), 52, {"exemptions": 1}), D("42.48"))
        # Married jointly, two exemptions: 45,500 taxable; 2,138.75 - 220 = 1,918.75; / 52 = 36.90.
        self.assertEqual(withholding("DE", D("1000.00"), 52, {"exemptions": 2}, "mfj"), D("36.90"))
        self.assertEqual(withholding("DE", D("50.00"), 52, {"exemptions": 1}), D("0.00"))

    def test_kentucky_formula_examples(self):
        self.assertEqual(withholding("KY", D("3270"), 12, None), D("104.65"))
        # the publication prints "$47" for 1,247.40 / 26; the formula gives 47.98
        self.assertEqual(withholding("KY", D("1500"), 26, None), D("47.98"))

    def test_pennsylvania_is_a_flat_rate_on_compensation(self):
        self.assertEqual(withholding("PA", D("1000"), 26, None), D("30.70"))

    def test_arizona_uses_the_elected_percentage_or_two_percent_without_a_form(self):
        self.assertEqual(withholding("AZ", D("1000"), 26, None), D("20.00"))
        self.assertEqual(withholding("AZ", D("1000"), 26, {"percent": "3.5", "additional": "5"}), D("40.00"))
        self.assertEqual(withholding("AZ", D("1000"), 26, {"percent": "0"}), D("0.00"))
        with self.assertRaises(StateWithholdingError):
            withholding("AZ", D("1000"), 26, {"percent": "4"})

    def test_michigan_deducts_exemptions_by_pay_period(self):
        # (1000 - 2 x 5900 / 26) x 4.25% = (1000 - 453.85) x .0425
        self.assertEqual(withholding("MI", D("1000"), 26, {"exemptions": 2}), D("23.21"))
        self.assertEqual(withholding("MI", D("1000"), 26, None), D("42.50"))


class StatusBasedStateTests(unittest.TestCase):
    def test_louisiana_formula_examples(self):
        self.assertEqual(withholding("LA", D("700"), 52, {"block_a": 1}), D("13.98"))
        self.assertEqual(withholding("LA", D("4600"), 26, {"block_a": 2}), D("111.54"))
        self.assertEqual(withholding("LA", D("700"), 52, {"block_a": 0}), D("21.63"))
        with self.assertRaises(StateWithholdingError):
            withholding("LA", D("700"), 52, None)

    def test_georgia_percentage_method_example_and_effective_date(self):
        self.assertEqual(withholding("GA", D("2000"), 24, {"dependents": 1}, "mfj", date(2026, 6, 1)), D("27.03"))
        self.assertEqual(withholding("GA", D("2000"), 24, None, "single", date(2026, 6, 1)), D("68.61"))
        for day in (date(2025, 6, 30), None):
            with self.assertRaises(StateWithholdingError):
                withholding("GA", D("2000"), 24, None, "single", day)

    def test_georgia_and_utah_before_the_2026_changes(self):
        # Georgia: (2000 - 500) x 5.19%. Utah weekly single: 18 - (9 - 3).
        self.assertEqual(withholding("GA", D("2000"), 24, None, "single", date(2026, 5, 8)), D("77.85"))
        self.assertEqual(withholding("UT", D("400"), 52, None, "single", date(2026, 5, 29)), D("12"))

    def test_utah_schedule_examples_and_effective_date(self):
        day = date(2026, 7, 1)
        for wages, periods, status, tax in (("400", 52, "single", "12"), ("2600", 26, "single", "116"),
                                            ("1200", 24, "mfj", "18"), ("7800", 12, "mfj", "347"),
                                            ("9000", 4, "single", "367")):
            with self.subTest(wages=wages):
                self.assertEqual(withholding("UT", D(wages), periods, None, status, day), D(tax))
        with self.assertRaises(StateWithholdingError):
            withholding("UT", D("400"), 52, None, "single", date(2025, 5, 29))
