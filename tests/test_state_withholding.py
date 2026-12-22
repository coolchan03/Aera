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
            withholding("CA", D("800"), 52, {})
