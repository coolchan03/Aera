import unittest
from decimal import Decimal as D

from aera.tax_estimate import ESTIMATE_LABEL, TaxEstimateError, estimate_employer_payroll_taxes


class EmployerPayrollEstimateTests(unittest.TestCase):
    def test_under_wage_base_uses_table_rates_exactly(self):
        result = estimate_employer_payroll_taxes(2026, [D("50000")])
        lines = {l["key"]: l for l in result["lines"]}
        self.assertEqual(lines["ss_employer"]["amount"], D("3100.000"))
        self.assertEqual(lines["medicare_employer"]["amount"], D("725.00"))
        self.assertEqual(lines["futa"]["amount"], D("420.000"))

    def test_social_security_stops_at_the_table_wage_base(self):
        result = estimate_employer_payroll_taxes(2026, [D("200000")])
        ss = {l["key"]: l for l in result["lines"]}["ss_employer"]
        self.assertEqual(ss["amount"], D("184500") * D("0.062"))
        self.assertEqual(ss["taxable_wages"], D("184500"))

    def test_every_line_is_labelled_and_cites_sources(self):
        result = estimate_employer_payroll_taxes(2026, [D("50000")])
        self.assertEqual(ESTIMATE_LABEL, "estimate, not for filing")
        for line in result["lines"]:
            self.assertTrue(line["label"].startswith("estimate, not for filing"))
            self.assertTrue(line["sources"])

    def test_missing_table_values_are_excluded_and_reported(self):
        from aera.tax_rules import MISSING, get_year
        table = get_year(2026)
        result = estimate_employer_payroll_taxes(2026, [D("50000")])
        keys = {l["key"] for l in result["lines"]}
        excluded = {m["key"] for m in result["not_estimated"]}
        # Income-tax withholding is never estimated by this module.
        self.assertNotIn("income_tax_withholding", keys)
        # Exclusion must track the table: reported only when the table value is MISSING.
        self.assertEqual("income_tax_withholding" in excluded,
                         table.income_tax_percentage_method is MISSING)
        self.assertEqual("futa_net" in excluded, table.futa_net_rate is MISSING)

    def test_unknown_year_and_bad_wages_are_rejected(self):
        with self.assertRaises(TaxEstimateError):
            estimate_employer_payroll_taxes(1999, [D("1")])
        with self.assertRaises(TaxEstimateError):
            estimate_employer_payroll_taxes(2026, [50000.0])
        with self.assertRaises(TaxEstimateError):
            estimate_employer_payroll_taxes(2026, [D("-1")])


class TaxBasisWithEstimatesTests(unittest.TestCase):
    def test_estimates_reduce_tax_adjusted_income_and_stay_labelled(self):
        from aera.tax_basis import tax_basis_with_estimates
        result = tax_basis_with_estimates(D("300000"), 2026, [D("50000")], caller_adjustments=[])
        self.assertEqual(result["tax_adjusted_income"], D("300000") - D("4245"))
        self.assertTrue(all(l["label"].startswith(ESTIMATE_LABEL) for l in result["lines"]))
        self.assertTrue(result["draft"])

    def test_caller_adjustments_are_still_required(self):
        from aera.tax_basis import TaxBasisError, tax_basis_with_estimates
        with self.assertRaises(TaxBasisError):
            tax_basis_with_estimates(D("300000"), 2026, [D("50000")], caller_adjustments=None)
