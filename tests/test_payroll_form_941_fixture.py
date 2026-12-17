"""Form 941 draft checked against the IRS instructions dated March 2026 (M17.01).

The fixture records the dated source and its published figures. The quarter
below is worked out by hand from those figures, independently of Aera's code.
"""
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import unittest

from aera.payroll import (PayrollRunBook, TaxableWageBaseRuleBook, prepare_form_941_2026,
                          reconcile_taxable_wage_bases)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "irs" / "form-941-2026-03.json")
                     .read_text(encoding="utf-8"))
VALUES = FIXTURE["values"]


class Form941FixtureTests(unittest.TestCase):
    def setUp(self):
        self.rules = TaxableWageBaseRuleBook()
        self.rules.register(jurisdiction="US-SocialSecurity", version="2026",
                            annual_wage_cap=VALUES["social_security_wage_base"],
                            effective_on=date(2026, 1, 1), source_id="irs-i941-2026-03-wage-base")
        self.rules.register(jurisdiction="US-Medicare", version="2026", annual_wage_cap=None,
                            effective_on=date(2026, 1, 1), source_id="irs-i941-2026-03-medicare")
        self.book = PayrollRunBook()
        # Employee X: $25,000 a month January to June ($150,000), then $20,000 a month.
        # Social security stops at $184,500: July 20,000 (170,000), August 14,500, September 0.
        pays = [(date(2026, month, 15), "25000.00", "25000.00") for month in range(1, 7)]
        pays += [(date(2026, 7, 15), "20000.00", "20000.00"), (date(2026, 8, 14), "20000.00", "14500.00"),
                 (date(2026, 9, 15), "20000.00", "0.00")]
        for paid, gross, social_security in pays:
            self.add(f"x-{paid.month:02d}", "emp-x", paid, gross, social_security)
        # Employee Y: one $20,000 run in August, all of it under the cap.
        self.add("y-08", "emp-y", date(2026, 8, 14), "20000.00", "20000.00")

    def add(self, run_id, employee, paid, gross, social_security):
        fit = "3000.00" if paid.month >= 7 else "4000.00"
        net = format(Decimal(gross) - Decimal(fit), ".2f")
        run = self.book.record(
            run_id, employee, gross, net, "rules-2026", source_id=f"payroll-{run_id}", pay_date=paid,
            earnings={"regular": gross}, deductions={"federal_income_tax": fit},
            employer_liabilities={}, jurisdictional_wages={
                "US-SocialSecurity": {"taxable_wages": social_security, "source_ids": (f"ss-{run_id}",)},
                "US-Medicare": {"taxable_wages": gross, "source_ids": (f"medicare-{run_id}",)}})
        self.book.approve(run.run_id, "approver")

    def test_fixture_is_the_dated_march_2026_revision(self):
        self.assertEqual(FIXTURE["page_revised"], "03/2026")
        self.assertEqual(VALUES["social_security_wage_base"], "184500.00")
        self.assertEqual(VALUES["additional_medicare_threshold"], "200000.00")

    def test_third_quarter_lines_match_the_hand_worked_return(self):
        quarter = dict(period_start=date(2026, 7, 1), period_end=date(2026, 9, 30))
        caps = reconcile_taxable_wage_bases(self.book, self.rules, **quarter)
        self.assertTrue(caps["reconciled"])
        social_security = caps["jurisdictions"]["US-SocialSecurity"]
        medicare = caps["jurisdictions"]["US-Medicare"]
        # Line 5a wages: X 20,000 + 14,500 + 0 and Y 20,000 = 54,500. Line 5c: 3 x 20,000 + 20,000 = 80,000.
        self.assertEqual((social_security["taxable_wages"], medicare["taxable_wages"]),
                         ("54500.00", "80000.00"))
        summary = self.book.statutory_summary(**quarter)
        # X passes $200,000 in September (190,000 before, 210,000 after): $10,000 for line 5d.
        form = prepare_form_941_2026(
            summary, employee_count=2, social_security_wages=social_security["taxable_wages"],
            social_security_tips="0.00", medicare_wages=medicare["taxable_wages"],
            additional_medicare_wages="10000.00", deposits="21000.00",
            taxable_wage_source_ids={
                "social_security_wages": social_security["wage_source_ids"],
                "social_security_tips": ("no-tips-reported-q3",),
                "medicare_wages": medicare["wage_source_ids"],
                "additional_medicare_wages": ("medicare-x-09",)})
        lines = form["lines"]
        expected = {
            "2": "80000.00",                    # 3 x 20,000 + 20,000
            "3": "12000.00",                    # 4 x 3,000 withheld
            "5a_tax": "6758.00",                # 54,500 x 0.124
            "5c_tax": "2320.00",                # 80,000 x 0.029
            "5d_tax": "90.00",                  # 10,000 x 0.009
            "5e": "9168.00",                    # 6,758 + 2,320 + 90
            "6": "21168.00",                    # 12,000 + 9,168
            "10": "21168.00", "12": "21168.00",
            "13": "21000.00", "14": "168.00", "15a": "0.00",
        }
        self.assertEqual({key: lines[key] for key in expected}, expected)
        self.assertEqual(form["revision"], FIXTURE["page_revised"])
        self.assertEqual(form["quarter"], 3)
        multipliers = {"5a": Decimal(lines["5a_tax"]) / Decimal(lines["5a_wages"]),
                       "5c": Decimal(lines["5c_tax"]) / Decimal(lines["5c_wages"]),
                       "5d": Decimal(lines["5d_tax"]) / Decimal(lines["5d_wages"])}
        self.assertEqual(multipliers, {line: Decimal(VALUES[f"line_{line}_multiplier"])
                                       for line in multipliers})


if __name__ == "__main__":
    unittest.main()
