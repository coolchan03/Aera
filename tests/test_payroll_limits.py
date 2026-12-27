"""Retirement deferral limits, unemployment status and the optional liability accounts. Synthetic data."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera.payroll_roles import PAYROLL_ROLES
from aera.payroll_v1 import (EmployeeInput, PayRun, PayrollV1Error, StateRules, W4Inputs, approve_run,
                             employee_result, journal_for_run, result_from_dict, result_to_dict)

W4 = W4Inputs(False, D(0), D(0), D(0), D(0))


def person(**extra):
    values = dict(prior_deferrals=D(0))
    values.update(extra)
    return EmployeeInput("E1", "Test", values.pop("state", "TX"), "single", 26, None, D(0), None, D("2000"), D(40),
                         D("1.5"), W4, **values)


def figure(**extra):
    return employee_result(person(**extra), 2026, StateRules(), date(2026, 6, 5))


class DeferralLimit(unittest.TestCase):
    def test_limit_and_catch_up(self):
        figure(retirement=D("500"), prior_deferrals=D("24000"))
        with self.assertRaisesRegex(PayrollV1Error, "over the limit"):
            figure(retirement=D("500"), roth=D("1"), prior_deferrals=D("24000"))
        figure(retirement=D("500"), prior_deferrals=D("32000"), deferral_catch_up="50")
        figure(retirement=D("500"), prior_deferrals=D("35250"), deferral_catch_up="60")
        with self.assertRaises(PayrollV1Error):
            figure(retirement=D("500"), prior_deferrals=D("16800"), retirement_plan="simple")

    def test_round_trip(self):
        result = figure(retirement=D("100"), prior_deferrals=D("50"), suta_status="exempt: church employer")
        self.assertEqual(result_from_dict(result_to_dict(result)), result)


class UnemploymentStatus(unittest.TestCase):
    def test_needs_a_reason_and_no_rate(self):
        result = figure(suta_status="reimbursing: nonprofit election on file")
        self.assertEqual((result.suta_employer, result.suta_figured), (D("0"), True))
        for bad in ({"suta_status": "exempt"}, {"suta_status": "exempt: x", "suta_rate": D("2.7")}):
            with self.assertRaises(PayrollV1Error):
                figure(**bad)


class OptionalAccounts(unittest.TestCase):
    def journal(self, accounts):
        result = figure(state="AZ")
        run = approve_run(PayRun("R", date(2026, 6, 5), 2026, "P", "draft", "", (result,)), "A")
        return result, dict(journal_for_run(run, accounts).lines)

    def test_split_only_when_mapped(self):
        base = {r.key: r.key for r in PAYROLL_ROLES if r.required}
        result, lines = self.journal(base)
        self.assertEqual(-lines["withholding"], result.income_tax + result.state_income_tax)
        result, split = self.journal({r.key: r.key for r in PAYROLL_ROLES})
        self.assertEqual((-split["withholding"], -split["state_withholding"]),
                         (result.income_tax, result.state_income_tax))
        self.assertEqual(-split["medicare"], 2 * result.medicare_employee)
        self.assertEqual(sum(split.values()), 0)


if __name__ == "__main__":
    unittest.main()
