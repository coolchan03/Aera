import unittest
from decimal import Decimal

from aera.tax_rules import DRAFT_STATUS, TaxRulesError, get_year, MISSING


class DraftTaxTableTests(unittest.TestCase):
    def test_2026_values_carry_source_and_draft_flag(self):
        table = get_year(2026)
        self.assertEqual(table.status, DRAFT_STATUS)
        self.assertEqual(table.ss_wage_base, Decimal("184500"))
        self.assertEqual(table.ss_rate_employee, Decimal("0.062"))
        self.assertEqual(table.ss_rate_employer, Decimal("0.062"))
        self.assertEqual(table.medicare_rate, Decimal("0.0145"))
        self.assertEqual(table.additional_medicare_rate, Decimal("0.009"))
        self.assertEqual(table.additional_medicare_threshold, Decimal("200000"))
        self.assertEqual(table.futa_gross_rate, Decimal("0.060"))
        self.assertEqual(table.futa_wage_base, Decimal("7000"))
        for key in ("ss_wage_base", "ss_rate_employee", "futa_gross_rate"):
            self.assertTrue(table.sources[key], key)

    def test_unsourced_values_are_explicit_missing_not_guessed(self):
        table = get_year(2026)
        self.assertIs(table.futa_net_rate, MISSING)
        self.assertIs(table.income_tax_percentage_method, MISSING)
        self.assertIn("futa_net_rate", table.missing_keys())

    def test_unknown_year_is_rejected(self):
        with self.assertRaises(TaxRulesError):
            get_year(1999)


if __name__ == "__main__":
    unittest.main()
