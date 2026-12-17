"""Form 944-X (Rev. April 2025) against the IRS instructions (Rev. February 2026).

Expected values come from the IRS examples in the fixture or are worked out by
hand in the comments.
"""
from datetime import date
import json
from pathlib import Path
import unittest

from aera.payroll import PayrollError, prepare_form_944x

FIXTURES = Path(__file__).parent / "fixtures" / "irs"
F944X = json.loads((FIXTURES / "form-944x-2025-04.json").read_text(encoding="utf-8"))
EX = F944X["examples"]


def correction(**changes):
    values = dict(correcting_year=2025, discovered_on=date(2026, 12, 8), filed_on=date(2026, 12, 15),
                  process="adjusted", certifications=("4a",),
                  explanation="Wages for one employee were counted twice.",
                  source_ids=("payroll-register-2025",),
                  lines={"6": {"corrected": "700.00", "original": "900.00"},
                         "8": {"corrected": "700.00", "original": "900.00"},
                         "12": {"corrected": "700.00", "original": "900.00"}})
    values.update(changes)
    return prepare_form_944x(**values)


class Form944XFixtureTests(unittest.TestCase):
    def test_irs_examples_for_wages_counted_twice(self):
        result = correction()
        for line, key in (("6", "line_6_wages_decreased"), ("8", "line_8_social_security_decreased"),
                          ("12", "line_12_medicare_decreased")):
            for column in ("column_1", "column_2", "column_3", "column_4"):
                if column in EX[key]:
                    self.assertEqual(result["lines"][line][column], EX[key][column], (line, column))
        self.assertEqual(result["lines"]["8"]["rate"], F944X["multipliers"]["line_8"])
        # Line 22 and line 27: -24.80 + -5.80 = -30.60, a credit.
        self.assertEqual((result["22"], result["27"], result["credit_or_refund"], result["amount_owed"]),
                         ("-30.60", "-30.60", "30.60", "0.00"))
        self.assertNotIn("23", result)
        self.assertNotIn("correcting_quarter", result)
        self.assertEqual((result["form"], result["revision"]), ("944-X", F944X["revision"]))
        # A 2025 Form 944 counts as filed April 15, 2026; three years on is April 15, 2029.
        self.assertEqual(result["limitation_date"], "2029-04-15")
        self.assertIsNone(result["underreported_due_date"])

    def test_prior_year_administrative_withholding_error_is_due_by_january_31(self):
        example = EX["line_7_prior_year_administrative"]
        result = correction(discovered_on=date.fromisoformat(example["discovered_on"]),
                            filed_on=date(2026, 3, 20), certifications=(),
                            prior_year_administrative_error=True,
                            explanation="Line 2 showed 600.00 but 900.00 was withheld.",
                            lines={"7": {"corrected": example["column_1"], "original": example["column_2"]}})
        self.assertEqual((result["lines"]["7"]["column_3"], result["lines"]["7"]["column_4"]),
                         (example["column_3"], example["column_4"]))
        self.assertEqual((result["27"], result["amount_owed"]), ("300.00", "300.00"))
        # Found in 2026, so the extra tax is due January 31, 2027.
        self.assertEqual(result["underreported_due_date"], "2027-01-31")
        with self.assertRaisesRegex(PayrollError, "administrative error"):
            correction(discovered_on=date(2026, 3, 13), filed_on=date(2026, 3, 20), certifications=(),
                       lines={"7": {"corrected": "1300.00", "original": "900.00"}})

    def test_irs_period_of_limitations_example_needs_the_claim_process(self):
        example = EX["period_of_limitations"]
        wages = example["overreported_wages"]
        # 350.00 too much in 2023 social security and Medicare wages:
        # 350 x 0.124 = 43.40 and 350 x 0.029 = 10.15, so 53.55 back.
        lines = {"8": {"corrected": "0.00", "original": wages},
                 "12": {"corrected": "0.00", "original": wages}}
        discovered = date.fromisoformat(example["discovered_on"])
        with self.assertRaisesRegex(PayrollError, "claim process"):
            correction(correcting_year=example["year"], discovered_on=discovered,
                       filed_on=discovered, lines=lines)
        claim = correction(correcting_year=example["year"], discovered_on=discovered, filed_on=discovered,
                           process=example["process"], certifications=("5a",), lines=lines)
        self.assertEqual((claim["process_line"], claim["27"], claim["credit_or_refund"]),
                         ("2", "-53.55", "53.55"))
        self.assertEqual(claim["limitation_date"], example["file_by"])
        with self.assertRaisesRegex(PayrollError, "closed on 2027-04-15"):
            correction(correcting_year=2023, discovered_on=discovered, filed_on=date(2027, 4, 16),
                       process="claim", certifications=("5a",), lines=lines)

    def test_line_14_tax_adjustments_are_copied_with_their_sign(self):
        result = correction(certifications=("4c",), lines={
            "14": {"corrected": "-12.34", "original": "0.00"}},
            explanation="Fractions-of-cents adjustment was left off.")
        self.assertEqual((result["lines"]["14"]["column_3"], result["lines"]["14"]["column_4"], result["27"]),
                         ("-12.34", "-12.34", "-12.34"))

    def test_employer_share_only_and_refusals(self):
        # 200.00 less social security wages at the employer rate: -200 x 0.062 = -12.40.
        result = correction(certifications=("4b",), employer_share_only=("8",),
                            lines={"8": {"corrected": "700.00", "original": "900.00"}})
        self.assertEqual((result["lines"]["8"]["rate"], result["lines"]["8"]["column_4"]),
                         ("0.062", "-12.40"))
        with self.assertRaisesRegex(PayrollError, "only after it ends"):
            correction(discovered_on=date(2025, 12, 31))
        with self.assertRaisesRegex(PayrollError, "aren't supported"):
            correction(lines={"15": {"corrected": "1.00", "original": "0.00"}})
        with self.assertRaisesRegex(PayrollError, "claim process is only for overreported"):
            correction(process="claim", certifications=(), lines={
                "8": {"corrected": "1000.00", "original": "900.00"}})
        with self.assertRaisesRegex(PayrollError, "certification boxes"):
            correction(certifications=("5a",))


if __name__ == "__main__":
    unittest.main()
