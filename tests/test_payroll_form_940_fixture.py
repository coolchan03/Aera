"""Form 940 draft checked against the IRS's own 2026 worked example (M17.01).

Lines 4 and 5 come straight from the instructions. Lines 3, 6, 7, 8 and 12
follow from them by the line arithmetic the instructions give, worked by hand.
"""
from datetime import date
import json
from pathlib import Path
import unittest

from aera.payroll import (PayrollRunBook, TaxableWageBaseRuleBook, prepare_form_940_2026,
                          reconcile_taxable_wage_bases)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "irs" / "form-940-2026.json")
                     .read_text(encoding="utf-8"))
EXAMPLE = FIXTURE["worked_example"]


class Form940FixtureTests(unittest.TestCase):
    def test_irs_worked_example_lines(self):
        summary = {"period_start": "2026-01-01", "period_end": "2026-12-31",
                   "source_coverage_complete": True, "breakdown_complete": True,
                   "liabilities_reconciled": True, "gross_wages": "68000.00",
                   "source_ids": ("irs-i940-2026-example",)}
        form = prepare_form_940_2026(
            summary, employee_wages={name: {**values, "source_ids": (f"wages-{name}",)}
                                     for name, values in EXAMPLE["employees"].items()},
            line9_adjustment="0.00", line10_adjustment="0.00", line11_credit_reduction="0.00",
            deposits="126.00", adjustment_source_ids={
                "line9": ("all-wages-subject-to-state-tax",), "line10": ("state-tax-paid-on-time",),
                "line11": ("no-california-wages",)})
        lines = form["lines"]
        self.assertEqual((lines["4"], lines["5"]), (EXAMPLE["line_4"], EXAMPLE["line_5"]))
        expected = {"3": "68000.00",   # 44,000 + 8,000 + 16,000
                    "6": "47000.00",   # line 4 + line 5
                    "7": "21000.00",   # 68,000 - 47,000, which is 3 x the $7,000 base
                    "8": "126.00",     # 21,000 x 0.006
                    "12": "126.00", "14": "0.00", "15a": "0.00"}
        self.assertEqual({key: lines[key] for key in expected}, expected)
        self.assertIsNone(form["quarterly_liabilities"])  # Part 5 only when line 12 > $500

    def test_wage_cap_reconciliation_gives_the_same_line_7(self):
        """The year's runs, checked against a sourced $7,000 rule, land on line 7."""
        rules = TaxableWageBaseRuleBook()
        rules.register(jurisdiction="US-FUTA", version="2026",
                       annual_wage_cap=FIXTURE["values"]["futa_wage_base"],
                       excluded_earnings=("exempt_benefits",), effective_on=date(2026, 1, 1),
                       source_id="irs-i940-2026")
        # Joan: first run 22,000 - 2,000 = 20,000 subject, capped at 7,000; then nothing.
        # Sara: 4,000 - 500 = 3,500, then 4,000 of which 3,500 remains.
        # John: 8,000 - 2,000 = 6,000, then 8,000 of which 1,000 remains.
        by_hand = {"e1-1": "7000.00", "e1-2": "0.00", "e2-1": "3500.00", "e2-2": "3500.00",
                   "e3-1": "6000.00", "e3-2": "1000.00"}
        book = PayrollRunBook()
        for number, (name, values) in enumerate(EXAMPLE["employees"].items(), start=1):
            payments = float(values["payments"])
            exempt = float(values["exempt_payments"])
            # Two runs each: the exempt benefits ride on the first one.
            halves = [(date(2026, 3, 31), payments / 2), (date(2026, 9, 30), payments / 2)]
            for half, (paid, amount) in enumerate(halves, start=1):
                earnings = {"regular": format(amount - (exempt if half == 1 else 0), ".2f")}
                if half == 1:
                    earnings["exempt_benefits"] = format(exempt, ".2f")
                run_id = f"e{number}-{half}"
                book.record(run_id, f"emp-{number}", format(amount, ".2f"), format(amount, ".2f"),
                            "rules-2026", source_id=f"payroll-{run_id}", pay_date=paid,
                            earnings=earnings, deductions={}, employer_liabilities={},
                            jurisdictional_wages={"US-FUTA": {
                                "taxable_wages": by_hand[run_id], "source_ids": (f"futa-{run_id}",)}})
                book.approve(run_id, "approver")
        caps = reconcile_taxable_wage_bases(book, rules, period_start=date(2026, 1, 1),
                                            period_end=date(2026, 12, 31))
        self.assertTrue(caps["reconciled"])
        self.assertEqual({row["run_id"]: row["expected_taxable_wages"] for row in caps["runs"]}, by_hand)
        # 7,000 + 3,500 + 3,500 + 6,000 + 1,000 = 21,000, the IRS example's line 7.
        self.assertEqual(caps["jurisdictions"]["US-FUTA"]["taxable_wages"], "21000.00")


if __name__ == "__main__":
    unittest.main()
