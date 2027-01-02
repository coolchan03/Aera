"""A plain quarterly unemployment worksheet for states without their own form in Aera. Synthetic data."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import state_returns
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, approve_run, run_payroll


def run(run_id, gross, pay_date, state="GA"):
    worker = EmployeeInput("E1", "Test Worker", state, "single", 26, None, D(0), None, D(gross), D(80), D("1.5"),
                           W4Inputs(False, D(0), D(0), D(0), D(0)), suta_rate=D("2.0"),
                           period_start=str(pay_date.replace(day=1)), period_end=str(pay_date))
    return approve_run(run_payroll(run_id, pay_date, [worker], "P", 2026, StateRules()), "A")


class OtherStateWorksheetTests(unittest.TestCase):
    def test_wages_over_the_base_are_not_taxed(self):
        # Georgia's base in the DOL table is 9,500: 6,000 in Q1 and 6,000 in Q2 leaves 3,500 taxable in Q2.
        runs = [run("R1", "6000", date(2026, 2, 13)), run("R2", "6000", date(2026, 5, 15))]
        result = state_returns.build_return(runs, "ga", 2026, 2, "2.0")
        self.assertEqual((result.state, result.wage_base), ("GA", D("9500")))
        self.assertEqual((result.total_wages, result.total_taxable_wages, result.total_excess_wages),
                         (D("6000.00"), D("3500.00"), D("2500.00")))
        self.assertEqual(result.ui_contribution, D("70.00"))
        self.assertTrue(any("no form of its own" in w for w in result.warnings))
        labels = [label for label, _ in state_returns.worksheet_lines(result)]
        self.assertIn("Contribution (taxable wages x rate)", labels)
        self.assertTrue(state_returns.pdf_bytes(result, "Sample").startswith(b"%PDF"))

    def test_unknown_codes_and_unconfirmed_2027_bases_are_refused(self):
        with self.assertRaisesRegex(state_returns.StateReturnError, "No unemployment wage base"):
            state_returns.build_return([], "ZZ", 2026, 1, "1")


if __name__ == "__main__":
    unittest.main()
