"""2027 pay: figures from Publication 15 and 15-T (2027) and the state documents named in state_withholding."""
import unittest
from datetime import date
from decimal import Decimal as D

from aera import state_programs, state_withholding, tax_rules

PAID = date(2027, 1, 15)


def tax(state, wages, periods, answers, status="single"):
    return state_withholding.withholding(state, D(wages), periods, answers, status, PAID)


class FederalTests(unittest.TestCase):
    def test_brackets_and_wage_base(self):
        self.assertEqual(tax_rules.annual_percentage_tax(D("60025"), "single", year=2027), D("5987.00"))
        self.assertEqual(tax_rules.annual_percentage_tax(D("45900"), "married", year=2027), D("2560.00"))
        self.assertEqual(tax_rules.get_year(2027).ss_wage_base, D("192300"))
        self.assertEqual(tax_rules.annual_percentage_tax(D("57900"), "single"), D("5800.00"))  # 2026 unchanged


class StateTests(unittest.TestCase):
    def test_published_examples(self):
        self.assertEqual(tax("SC", "1000", 52, {"allowances": 3}), D("29.81"))  # WH-1603F example
        self.assertEqual(tax("CA", "2400", 24, {"allowances": 4}, "mfj"), D("2.52"))  # Method B example E
        self.assertEqual(tax("CA", "4750", 12, {"allowances": 4}, "mfj"), D("3.93"))  # example F

    def test_flat_and_bracket_states(self):
        self.assertEqual(tax("IL", "1000", 52, {"line1": 1}), D("46.62"))  # (1000 - 3025/52) x 4.95%
        self.assertEqual(tax("AZ", "1000", 26, {}), D("20.00"))
        self.assertEqual(tax("CO", "1000", 52, {}), D("35.15"))  # 46500 taxable: 925 + 4.2% of 21500, / 52
        self.assertEqual(tax("NY", "1000", 52, {}), D("42.29"))  # 572 + 5.3% of (44600 - 13900), / 52

    def test_a_state_without_a_2027_document_is_refused(self):
        with self.assertRaisesRegex(state_withholding.StateWithholdingError, "2027"):
            tax("KY", "1000", 52, {})

    def test_programs(self):
        rows = dict((c, a) for c, a, _e in state_programs.contributions("CA", D("1000"), D("0"), year=2027))
        self.assertEqual(rows["CA-SDI"], D("14.00"))
        rows = state_programs.contributions("NY", D("1000"), D("99000"), periods=52, year=2027)
        self.assertEqual(dict((c, a) for c, a, _e in rows)["NY-PFL"], D("4.33"))  # up to the 451.81 cap
        with self.assertRaisesRegex(state_programs.StateProgramError, "2027"):
            state_programs.contributions("WA", D("1000"), D("0"), year=2027)


class PayRunTests(unittest.TestCase):
    def run_one(self, state, **extra):
        from aera import payroll_v1 as p
        employee = p.EmployeeInput(employee_id="E1", name="Synthetic", state=state, salary=D("1000"),
                                   hourly_rate=None, regular_hours=D("0"), overtime_hours=D("0"),
                                   pay_periods=52, overtime_threshold=D("40"), overtime_multiplier=D("1.5"),
                                   filing_status="single", w4=p.W4Inputs(False, D("0"), D("0"), D("0"), D("0")),
                                   prior_ss=D("0"), prior_medicare=D("0"), prior_futa=D("0"), prior_suta=D("0"),
                                   **extra)
        return p.employee_result(employee, 2027, p.StateRules(), PAID)

    def test_texas_needs_the_wage_base_from_the_notice(self):
        from aera import payroll_v1 as p
        self.assertEqual(self.run_one("TX").suta_employer, D("0.00"))
        with self.assertRaisesRegex(p.PayrollV1Error, "wage base"):
            self.run_one("TX", suta_rate=D("2.7"))
        self.assertEqual(self.run_one("TX", suta_rate=D("2.7"), suta_wage_base=D("9000")).suta_employer, D("27.00"))
        self.assertEqual(self.run_one("WY", suta_rate=D("2")).suta_wage_base, D("34900"))


if __name__ == "__main__":
    unittest.main()


class LaterStateTests(unittest.TestCase):
    def test_indiana_nc_and_minnesota(self):
        answers = {"exemptions": 5, "dependents": 3, "first_time_dependents": 1, "adopted": 2, "local_rate": "1"}
        self.assertEqual(tax("IN", "800", 52, answers), D("18.45"))  # Departmental Notice #1 example
        self.assertEqual(tax("NC", "450", 52, {"allowances": 2}), D("4.00"))  # NC-30 annualized method
        self.assertEqual(tax("MN", "1000", 52, {"allowances": 0}), D("52.13"))
