import unittest
from decimal import Decimal

from aera.payroll import payroll_cost_view
from aera.tax_rules import TaxRulesError


def view(**changes):
    args = dict(gross=Decimal("1000.00"), tax_year=2026, prior_ss_wages=Decimal("0"),
                prior_medicare_wages=Decimal("0"), prior_futa_wages=Decimal("0"),
                income_tax_withholding=Decimal("100.00"), other_deductions=Decimal("0"))
    args.update(changes)
    return payroll_cost_view(**args)


class PayrollCostViewTests(unittest.TestCase):
    def test_management_and_tax_views_side_by_side(self):
        result = view()
        self.assertEqual(result["ss_employee"], Decimal("62.00"))
        self.assertEqual(result["ss_employer"], Decimal("62.00"))
        self.assertEqual(result["medicare_employee"], Decimal("14.50"))
        self.assertEqual(result["futa_employer"], Decimal("60.00"))
        self.assertEqual(result["net_pay"], Decimal("823.50"))
        self.assertEqual(result["management"]["total_employer_cost"], Decimal("1136.50"))
        self.assertEqual(result["management"]["employer_taxes"], Decimal("136.50"))
        self.assertEqual(result["tax"]["employee_withholdings"], Decimal("176.50"))
        self.assertEqual(result["tax"]["employer_fica"], Decimal("76.50"))

    def test_social_security_stops_at_the_wage_base(self):
        result = view(prior_ss_wages=Decimal("184000"))
        self.assertEqual(result["ss_employee"], Decimal("31.00"))  # only 500 remains under the base

    def test_futa_stops_at_its_wage_base(self):
        result = view(prior_futa_wages=Decimal("6500"))
        self.assertEqual(result["futa_employer"], Decimal("30.00"))

    def test_additional_medicare_applies_only_above_threshold_and_is_employee_only(self):
        result = view(gross=Decimal("2000.00"), prior_medicare_wages=Decimal("199000"))
        self.assertEqual(result["additional_medicare_employee"], Decimal("9.00"))  # 1000 above 200000
        self.assertNotIn("additional_medicare_employer", result)

    def test_missing_income_tax_method_requires_caller_supplied_withholding(self):
        with self.assertRaises(TaxRulesError):
            view(income_tax_withholding=None)

    def test_futa_is_reported_at_gross_rate_with_credit_flag(self):
        result = view()
        self.assertTrue(result["futa_credit_applied"] is False)
        self.assertEqual(result["futa_rate_used"], Decimal("0.060"))


if __name__ == "__main__":
    unittest.main()
