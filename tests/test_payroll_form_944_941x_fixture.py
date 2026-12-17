"""Form 944 for 2026 and Form 941-X (Rev. April 2026) against dated IRS fixtures (M17.01).

The 941-X figures are the worked examples printed in the IRS instructions; the
944 year is worked out by hand below, independently of Aera's code.
"""
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import unittest

from aera.payroll import PayrollError, PayrollRunBook, prepare_form_941x, prepare_form_944_2026

FIXTURES = Path(__file__).parent / "fixtures" / "irs"
F944 = json.loads((FIXTURES / "form-944-2026.json").read_text(encoding="utf-8"))
F941X = json.loads((FIXTURES / "form-941x-2026-04.json").read_text(encoding="utf-8"))
EX = F941X["examples"]


def correction(**changes):
    values = dict(correcting_year=2026, correcting_quarter=1, discovered_on=date(2026, 5, 12),
                  filed_on=date(2026, 5, 20), process="adjusted", certifications=("4a",),
                  explanation="Wages for one employee were counted twice.",
                  source_ids=("payroll-register-q1",),
                  lines={"6": {"corrected": "7000.00", "original": "9000.00"},
                         "8": {"corrected": "7000.00", "original": "9000.00"},
                         "12": {"corrected": "7000.00", "original": "9000.00"}})
    values.update(changes)
    return prepare_form_941x(**values)


class Form944FixtureTests(unittest.TestCase):
    def test_a_full_year_matches_the_hand_worked_return(self):
        book = PayrollRunBook()
        # One employee paid $5,000 a month with $500 federal income tax withheld.
        for month in range(1, 13):
            run = book.record(f"r-{month:02d}", "emp-1", "5000.00", "4500.00", "rules-2026",
                              source_id=f"payroll-{month:02d}", pay_date=date(2026, month, 25),
                              earnings={"regular": "5000.00"},
                              deductions={"federal_income_tax": "500.00"}, employer_liabilities={})
            book.approve(run.run_id, "approver")
        summary = book.statutory_summary(date(2026, 1, 1), date(2026, 12, 31))
        # Each month: 5,000 x (0.124 + 0.029) = 765.00, plus 500.00 withheld = 1,265.00.
        form = prepare_form_944_2026(
            summary, filing_requirement_confirmed=True, social_security_wages="60000.00",
            social_security_tips="0.00", medicare_wages="60000.00", additional_medicare_wages="0.00",
            taxable_wage_source_ids={"social_security_wages": ("register-2026",),
                                     "social_security_tips": ("no-tips-2026",),
                                     "medicare_wages": ("register-2026",),
                                     "additional_medicare_wages": ("under-threshold-2026",)},
            adjustments="0.00", adjustment_source_ids=("no-adjustments-2026",), research_credit="0.00",
            research_credit_source_ids=("no-credit-2026",), deposits="15000.00",
            deposit_source_ids=("eftps-2026",), monthly_liabilities=["1265.00"] * 12)
        lines = form["lines"]
        expected = {"1": "60000.00", "2": "6000.00",
                    "4a_tax": "7440.00",   # 60,000 x 0.124
                    "4c_tax": "1740.00",   # 60,000 x 0.029
                    "4e": "9180.00", "5": "15180.00", "9": "15180.00",
                    "10": "15000.00", "11": "180.00", "13m": "15180.00"}
        self.assertEqual({key: lines[key] for key in expected}, expected)
        values = F944["values"]
        self.assertEqual(Decimal(lines["4a_tax"]) / Decimal(lines["4a_wages"]),
                         Decimal(values["line_4a_multiplier"]))
        self.assertEqual(Decimal(lines["4c_tax"]) / Decimal(lines["4c_wages"]),
                         Decimal(values["line_4c_multiplier"]))
        self.assertFalse(lines["13_threshold_under_2500"])


class Form941XFixtureTests(unittest.TestCase):
    def test_irs_examples_for_wages_counted_twice(self):
        form = correction()
        rows = form["lines"]
        for key, example in (("8", "line_8_social_security_decreased"),
                             ("12", "line_12_medicare_decreased")):
            with self.subTest(line=key):
                self.assertEqual({column: rows[key][column] for column in EX[example]}, EX[example])
        self.assertNotIn("column_4", rows["6"])
        # -248.00 + -58.00 = -306.00, a credit under the adjusted process.
        self.assertEqual((form["23"], form["27"], form["credit_or_refund"], form["amount_owed"]),
                         ("-306.00", "-306.00", "306.00", "0.00"))
        self.assertEqual(form["process_line"], "1")
        self.assertIsNone(form["underreported_due_date"])
        self.assertEqual(rows["8"]["rate"], F941X["multipliers"]["line_8"])

    def test_prior_year_administrative_withholding_errors(self):
        lines = {"7": {"corrected": "9000.00", "original": "6000.00"},
                 "13": {"corrected": "30000.00", "original": "3000.00"}}
        values = dict(correcting_year=2025, correcting_quarter=4, discovered_on=date(2026, 3, 6),
                      filed_on=date(2026, 3, 20), certifications=(), lines=lines)
        with self.assertRaisesRegex(PayrollError, "administrative error"):
            correction(**values)
        form = correction(**values, prior_year_administrative_error=True)
        self.assertEqual(form["lines"]["7"]["column_4"], EX["line_7_prior_year_administrative"]["column_4"])
        self.assertEqual(form["lines"]["13"]["column_3"], EX["line_13_prior_year_administrative"]["column_3"])
        # 27,000 x 0.009 = 243.00; with 3,000.00 on line 7 the total owed is 3,243.00.
        self.assertEqual((form["lines"]["13"]["column_4"], form["27"], form["amount_owed"]),
                         ("243.00", "3243.00", "3243.00"))
        # Found March 6, 2026, in the first quarter, so it's due with that return: April 30.
        self.assertEqual(form["underreported_due_date"], "2026-04-30")

    def test_employer_share_only_uses_the_half_rate(self):
        lines = {"8": {"corrected": "7000.00", "original": "9000.00"}}
        with self.assertRaisesRegex(PayrollError, "4b or 5c"):
            correction(lines=lines, employer_share_only=("8",))
        form = correction(lines=lines, employer_share_only=("8",), certifications=("4b",))
        # -2,000 x 0.062 = -124.00.
        self.assertEqual(form["lines"]["8"]["column_4"], "-124.00")
        with self.assertRaisesRegex(PayrollError, "decrease"):
            correction(lines={"8": {"corrected": "9000.00", "original": "7000.00"}},
                       employer_share_only=("8",), certifications=("4b",))

    def test_process_certification_and_limitation_rules(self):
        with self.assertRaisesRegex(PayrollError, "claim process is only for overreported"):
            correction(process="claim", certifications=("5a",),
                       lines={"12": {"corrected": "9000.00", "original": "7000.00"}})
        self.assertEqual(correction(process="claim", certifications=("5a",))["process_line"], "2")
        with self.assertRaisesRegex(PayrollError, "certification"):
            correction(certifications=())
        with self.assertRaisesRegex(PayrollError, "certification boxes"):
            correction(certifications=("5a",))
        # Wages paid in 2022: the period of limitations closed April 15, 2026.
        closed = dict(correcting_year=2022, discovered_on=date(2026, 1, 2))
        claim = dict(process="claim", certifications=("5a",))
        correction(**closed, **claim, filed_on=date(2026, 4, 15))
        with self.assertRaisesRegex(PayrollError, "2026-04-15"):
            correction(**closed, **claim, filed_on=date(2026, 4, 16))
        # In the last 90 days (from 2026-01-16) overreported tax must use the claim process.
        # 2026-04-15 minus 90 days is 2026-01-15, the last day the adjusted process is allowed.
        correction(**closed, filed_on=date(2026, 1, 15))
        with self.assertRaisesRegex(PayrollError, "last 90 days"):
            correction(**closed, filed_on=date(2026, 1, 16))
        with self.assertRaisesRegex(PayrollError, "cent precision"):
            correction(lines={"6": {"corrected": "9000.005", "original": "7000.00"}})
        with self.assertRaisesRegex(PayrollError, "aren't supported"):
            correction(lines={"9": {"corrected": "1.00", "original": "0.00"}})
        with self.assertRaisesRegex(PayrollError, "after it ends"):
            correction(discovered_on=date(2026, 3, 31), filed_on=date(2026, 4, 1))
        with self.assertRaisesRegex(PayrollError, "nothing to correct"):
            correction(lines={"6": {"corrected": "9000.00", "original": "9000.00"}})
        with self.assertRaisesRegex(PayrollError, "explanation"):
            correction(explanation=" ")


if __name__ == "__main__":
    unittest.main()
