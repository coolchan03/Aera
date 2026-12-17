"""State withholding from a sourced table.

The table here is synthetic (jurisdiction "US-ZZ"), so every expected value is
worked by hand below rather than taken from Aera's own output.
"""
import unittest
from datetime import date

from aera.federal_withholding import FormW4
from aera.payroll import PayrollCalculator, PayrollError, PayrollTaxRuleBook
from aera.state_withholding import (StateCertificate, StateWithholdingError,
                                    StateWithholdingTable, state_income_tax_withholding)


def table_data(**changes):
    data = {
        "jurisdiction": "US-ZZ", "source_id": "zz-withholding-2026",
        "title": "Synthetic 2026 withholding guide", "effective_from": "2026-01-01",
        "effective_to": "2026-12-31",
        "standard_deduction": {"single": "3000", "married": "6000"},
        "allowance_deduction": "1000", "allowance_credit": "20",
        "brackets": {"single": [["0", "2"], ["10000", "4"], ["40000", "5.5"]],
                     "married": [["0", "2"], ["20000", "4"], ["80000", "5.5"]]},
        "pay_frequencies": ["weekly", "biweekly", "monthly"],
    }
    data.update(changes)
    return data


TABLE = StateWithholdingTable.from_mapping(table_data())


def withhold(wages, frequency, certificate, on=date(2026, 6, 5), table=TABLE):
    return state_income_tax_withholding(taxable_wages=wages, pay_frequency=frequency,
                                        certificate=certificate, pay_date=on, table=table)


class StateWithholdingTests(unittest.TestCase):
    def test_hand_worked_periods(self):
        # 2,000 x 26 = 52,000; less 3,000 standard and 2 x 1,000 allowances = 47,000.
        # Tax: 10,000 x 2% = 200; 30,000 x 4% = 1,200; 7,000 x 5.5% = 385; total 1,785.
        # Less 2 x 20 credit = 1,745; / 26 = 67.1153... = 67.12; plus 5.00 extra = 72.12.
        result = withhold("2000.00", "biweekly",
                          StateCertificate("US-ZZ", "single", 2, "5.00"))
        self.assertEqual(result["withholding"], "72.12")
        self.assertEqual(result["annual_taxable"], "47000.00")
        self.assertEqual(result["source_id"], "zz-withholding-2026")
        # 1,000 x 12 = 12,000 less 6,000 = 6,000 x 2% = 120 / 12 = 10.00.
        self.assertEqual(withhold("1000.00", "monthly",
                                  StateCertificate("US-ZZ", "married"))["withholding"], "10.00")
        # 50 x 52 = 2,600 is below the 3,000 standard deduction.
        self.assertEqual(withhold("50.00", "weekly",
                                  StateCertificate("US-ZZ", "single"))["withholding"], "0.00")
        # 4,000 x 12 = 48,000 less 3,000 and 5 x 1,000 = 40,000: 200 + 1,200 = 1,400;
        # less 5 x 20 credit = 1,300; / 12 = 108.333... = 108.33.
        self.assertEqual(withhold("4000.00", "monthly",
                                  StateCertificate("US-ZZ", "single", 5))["withholding"], "108.33")
        # An allowance credit larger than the tax leaves nothing to withhold.
        low = StateWithholdingTable.from_mapping(table_data(allowance_credit="500"))
        self.assertEqual(withhold("1000.00", "monthly",
                                  StateCertificate("US-ZZ", "married", 1), table=low)["withholding"],
                         "0.00")
        exempt = withhold("2000.00", "biweekly", StateCertificate("US-ZZ", "single", exempt=True))
        self.assertEqual((exempt["withholding"], exempt["exempt"]), ("0.00", True))

    def test_uncovered_inputs_are_refused(self):
        certificate = StateCertificate("US-ZZ", "single")
        cases = [
            (dict(on=date(2027, 1, 1)), "does not cover wages paid"),
            (dict(frequency="daily"), "does not cover 'daily'"),
            (dict(certificate=StateCertificate("US-YY", "single")), "different states"),
            (dict(certificate=StateCertificate("US-ZZ", "head_of_household")), "no filing status"),
            (dict(certificate=StateCertificate("US-ZZ", "single", True)), "whole number"),
            (dict(certificate=StateCertificate("US-ZZ", "single", 0, "1.00", True)), "exempt"),
            (dict(wages="10.005"), "whole cents"),
            (dict(wages=-1), "not negative"),
        ]
        for change, message in cases:
            arguments = {"wages": "100.00", "frequency": "weekly", "certificate": certificate}
            arguments.update(change)
            with self.subTest(message), self.assertRaisesRegex(StateWithholdingError, message):
                withhold(arguments.pop("wages"), arguments.pop("frequency"),
                         arguments.pop("certificate"), **arguments)

    def test_malformed_tables_are_refused(self):
        cases = [
            (dict(brackets={"single": [["100", "2"]], "married": [["0", "2"]]}), "start at 0"),
            (dict(brackets={"single": [["0", "2"], ["0", "3"]], "married": [["0", "2"]]}),
             "rise strictly"),
            (dict(brackets={"single": [["0", "101"]], "married": [["0", "2"]]}), "exceed 100"),
            (dict(standard_deduction={"single": "3000"}), "both a standard deduction"),
            (dict(pay_frequencies=["fortnightly"]), "Pay frequencies"),
            (dict(effective_to="2025-12-31"), "run in order"),
            (dict(source_id=" "), "Table source is required"),
        ]
        for change, message in cases:
            with self.subTest(message), self.assertRaisesRegex(StateWithholdingError, message):
                StateWithholdingTable.from_mapping(table_data(**change))
        data = table_data()
        del data["title"]
        with self.assertRaisesRegex(StateWithholdingError, "needs exactly"):
            StateWithholdingTable.from_mapping(data)

    def test_payroll_run_keeps_state_amount_and_source(self):
        result = PayrollCalculator().calculate_with_tax_rules(
            employee_id="emp-1", pay_date=date(2026, 6, 5), gross="2100.00",
            rule_id="rules-2026", tax_rules=PayrollTaxRuleBook(),
            federal_income_tax={"label": "federal_income_tax",
                                "w4": FormW4(2024, "single_or_separate"),
                                "pay_frequency": "biweekly", "taxable_wages": "2000.00"},
            state_income_tax=({"label": "zz_income_tax", "table": TABLE,
                               "certificate": StateCertificate("US-ZZ", "single", 2, "5.00"),
                               "pay_frequency": "biweekly", "taxable_wages": "2000.00"},))
        # 2,100.00 - 156.15 federal (Pub. 15-T example) - 72.12 state = 1,871.73.
        self.assertEqual(dict(result.deductions),
                         {"federal_income_tax": "156.15", "zz_income_tax": "72.12"})
        self.assertEqual(result.net, "1871.73")
        self.assertEqual(result.tax_source_ids["zz_income_tax"], "zz-withholding-2026")
        selection = {"label": "zz", "table": TABLE,
                     "certificate": StateCertificate("US-ZZ", "single"),
                     "pay_frequency": "biweekly", "taxable_wages": "2000.00"}
        for state, message in (
                ((selection, dict(selection, label="zz2")), "once per run"),
                ((dict(selection, taxable_wages="3000.00"),), "cannot exceed gross"),
                ((dict(selection, pay_frequency="daily"),), "does not cover"),
                ((dict(selection, extra=1),), "needs a label"),
                (selection, "sequence")):
            with self.subTest(message), self.assertRaisesRegex(PayrollError, message):
                PayrollCalculator().calculate_with_tax_rules(
                    employee_id="emp-1", pay_date=date(2026, 6, 5), gross="2100.00",
                    rule_id="rules-2026", tax_rules=PayrollTaxRuleBook(), state_income_tax=state)


if __name__ == "__main__":
    unittest.main()


class StateWithholdingAuditTests(unittest.TestCase):
    def test_statuses_and_shapes_are_checked(self):
        with self.assertRaisesRegex(StateWithholdingError, "given twice"):
            StateWithholdingTable.from_mapping(table_data(
                standard_deduction={"single": "3000", "single ": "3000", "married": "6000"},
                brackets={"single": [["0", "5"]], "married": [["0", "2"]]}))
        spaced = StateWithholdingTable.from_mapping(table_data(
            standard_deduction={" single": "3000", "married": "6000"}))
        self.assertIn("single", spaced.brackets)
        with self.assertRaisesRegex(StateWithholdingError, "Pay frequencies"):
            StateWithholdingTable.from_mapping(table_data(pay_frequencies=[["weekly"]]))
        with self.assertRaisesRegex(StateWithholdingError, "does not cover"):
            withhold("100.00", ["weekly"], StateCertificate("US-ZZ", "single"))
        with self.assertRaisesRegex(StateWithholdingError, "no filing status"):
            withhold("100.00", "weekly", StateCertificate("US-ZZ", ["single"]))
        direct = StateWithholdingTable("US-ZZ", "src", "t", date(2026, 1, 1), date(2026, 12, 31),
                                       {"single": "3000"}, "0", "0", {"single": [[0, 2]]}, ("weekly",))
        with self.assertRaisesRegex(StateWithholdingError, "from_mapping"):
            withhold("100.00", "weekly", StateCertificate("US-ZZ", "single"), table=direct)
