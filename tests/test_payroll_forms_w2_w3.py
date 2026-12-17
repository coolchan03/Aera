"""Forms W-2 and W-3 for 2026 against the IRS general instructions (M17.01).

Expected values come from the IRS example in the fixture or are worked out by
hand in the comments.
"""
from datetime import date
import json
from pathlib import Path
import unittest

from aera.payroll import PayrollError, PayrollRunBook, prepare_form_944_2026, prepare_forms_w2_w3_2026

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "irs" / "forms-w2-w3-2026.json")
                     .read_text(encoding="utf-8"))


def w2(b1, b2, b3, b4, b5, b6, b7="0.00", source="register"):
    return {"1": b1, "2": b2, "3": b3, "4": b4, "5": b5, "6": b6, "7": b7, "source_ids": (source,)}


def form_944(adjustments="0.00", liabilities=("1265.00",) * 12):
    book = PayrollRunBook()
    for month in range(1, 13):
        run = book.record(f"r-{month:02d}", "emp-1", "5000.00", "4500.00", "rules-2026",
                          source_id=f"payroll-{month:02d}", pay_date=date(2026, month, 25),
                          earnings={"regular": "5000.00"},
                          deductions={"federal_income_tax": "500.00"}, employer_liabilities={})
        book.approve(run.run_id, "approver")
    return prepare_form_944_2026(
        book.statutory_summary(date(2026, 1, 1), date(2026, 12, 31)), filing_requirement_confirmed=True,
        social_security_wages="60000.00", social_security_tips="0.00", medicare_wages="60000.00",
        additional_medicare_wages="0.00",
        taxable_wage_source_ids={"social_security_wages": ("register-2026",),
                                 "social_security_tips": ("no-tips-2026",),
                                 "medicare_wages": ("register-2026",),
                                 "additional_medicare_wages": ("under-threshold-2026",)},
        adjustments=adjustments, adjustment_source_ids=("adjustments-2026",), research_credit="0.00",
        research_credit_source_ids=("no-credit-2026",), deposits="15180.00",
        deposit_source_ids=("eftps-2026",), monthly_liabilities=list(liabilities))


class FormsW2W3Tests(unittest.TestCase):
    def test_irs_example_passes_the_rate_checks(self):
        example = FIXTURE["deceased_employee_example"]
        result = prepare_forms_w2_w3_2026({"sam": w2(*(example[f"box_{n}"] for n in range(1, 7)))},
                                          kind_of_payer="941")
        self.assertEqual(result["forms_w2"]["sam"]["4"], example["box_4"])
        self.assertEqual(result["warnings"], ())
        self.assertEqual(result["form_w3"]["c"], 1)

    def test_w3_totals_for_three_employees(self):
        employees = {
            # Tips of 2,000 sit in boxes 1, 5 and 7: 52,000 x 0.062 = 3,224.00; x 0.0145 = 754.00.
            "a": w2("52000.00", "5000.00", "50000.00", "3224.00", "52000.00", "754.00", "2000.00"),
            # 190,000 capped at 184,500: 11,439.00; 190,000 x 0.0145 = 2,755.00.
            "b": w2("190000.00", "30000.00", "184500.00", "11439.00", "190000.00", "2755.00"),
            # 20,000 deferred to a 401(k) stays in box 5: 240,000 x 0.0145 = 3,480.00,
            # plus 0.9% of the 40,000 over 200,000 = 360.00, so 3,840.00.
            "c": w2("220000.00", "50000.00", "184500.00", "11439.00", "240000.00", "3840.00"),
        }
        result = prepare_forms_w2_w3_2026(employees, kind_of_payer="941")
        self.assertEqual(result["warnings"], ())
        self.assertEqual(result["forms_w2"]["c"]["additional_medicare_wages"], "40000.00")
        self.assertEqual({box: result["form_w3"][box] for box in ("1", "2", "3", "4", "5", "6", "7")},
                         {"1": "462000.00", "2": "85000.00", "3": "419000.00", "4": "26102.00",
                          "5": "482000.00", "6": "7349.00", "7": "2000.00"})
        self.assertEqual(result["form_w3"]["c"], 3)
        self.assertIsNone(result["reconciliation"])

    def test_w3_reconciles_with_the_form_944(self):
        employee = w2("60000.00", "6000.00", "60000.00", "3720.00", "60000.00", "870.00")
        result = prepare_forms_w2_w3_2026({"emp-1": employee}, kind_of_payer="944",
                                          employer_returns=(form_944(),))
        # The 944 has 7,440.00 social security tax (twice 3,720.00) and 1,740.00 Medicare
        # tax (twice 870.00), and the same 6,000.00 withheld.
        self.assertTrue(result["reconciliation"]["reconciled"])
        self.assertEqual(dict(result["reconciliation"]["differences"]),
                         {"2": "0.00", "3": "0.00", "5": "0.00", "7": "0.00",
                          "social_security_tax": "0.00", "medicare_tax": "0.00",
                          "total_tax_with_adjustments": "0.00"})
        short = prepare_forms_w2_w3_2026({"emp-1": {**employee, "2": "5900.00"}}, kind_of_payer="944",
                                         employer_returns=(form_944(),))
        self.assertFalse(short["reconciliation"]["reconciled"])
        self.assertEqual(short["reconciliation"]["differences"]["2"], "100.00")
        with self.assertRaisesRegex(PayrollError, "all four 2026 quarterly Forms 941"):
            prepare_forms_w2_w3_2026({"emp-1": employee}, kind_of_payer="941",
                                     employer_returns=(form_944(),))

    def test_current_year_adjustments_count_in_the_tax_check(self):
        # Withheld per pay: 3,720.00 and 870.00. The 944 figures 7,440.00 + 1,740.00 = 9,180.00
        # and takes off 0.05 for fractions of cents on line 6. With the adjustment, the return's
        # 9,179.95 is 0.05 under twice the W-2 taxes, well inside a dollar.
        employee = w2("60000.00", "6000.00", "60000.00", "3720.00", "60000.00", "870.00")
        result = prepare_forms_w2_w3_2026(
            {"emp-1": employee}, kind_of_payer="944",
            employer_returns=(form_944("-0.05", ("1265.00",) * 11 + ("1264.95",)),))
        reconciliation = result["reconciliation"]
        self.assertEqual((reconciliation["returns"]["current_year_adjustments"],
                          reconciliation["differences"]["total_tax_with_adjustments"]), ("-0.05", "-0.05"))
        self.assertTrue(reconciliation["reconciled"])

    def test_a_hand_built_return_is_refused(self):
        import hashlib
        forged = {"form": "944", "tax_year": 2026, "lines": {"2": "6000.00"}}
        forged["sha256"] = hashlib.sha256(json.dumps(forged, sort_keys=True, separators=(",", ":"))
                                          .encode()).hexdigest()
        employee = w2("60000.00", "6000.00", "60000.00", "3720.00", "60000.00", "870.00")
        with self.assertRaisesRegex(PayrollError, "prepared Form 940, 941 or 944"):
            prepare_forms_w2_w3_2026({"emp-1": employee}, kind_of_payer="944", employer_returns=(forged,))

    def test_irs_limits_are_enforced(self):
        cases = {
            "wage base": w2("190000.00", "0.00", "184000.00", "11408.00", "190000.00", "2755.00", "1000.00"),
            "box 4 can't exceed": w2("1.00", "0.00", "184500.00", "11439.01", "184500.00", "2675.25"),
            "box 4 must be zero": w2("100.00", "0.00", "0.00", "6.20", "100.00", "1.45"),
            "box 6 must be zero": w2("100.00", "0.00", "0.00", "0.00", "0.00", "1.45"),
            "box 5 can't be less": w2("100.00", "0.00", "100.00", "6.20", "90.00", "1.31"),
            "cent precision": w2("100.001", "0.00", "100.00", "6.20", "100.00", "1.45"),
        }
        for message, record in cases.items():
            with self.subTest(message), self.assertRaisesRegex(PayrollError, message):
                prepare_forms_w2_w3_2026({"x": record}, kind_of_payer="941")
        # 1,000 x 0.062 = 62.00, so 60.00 withheld is flagged but not refused.
        flagged = prepare_forms_w2_w3_2026(
            {"x": w2("1000.00", "0.00", "1000.00", "60.00", "1000.00", "14.50")}, kind_of_payer="941")
        self.assertEqual(flagged["warnings"], ("x: box 4 is 60.00; 6.2% of boxes 3 and 7 is 62.00.",))


if __name__ == "__main__":
    unittest.main()
