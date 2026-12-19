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
        self.assertEqual(table.futa_net_rate, Decimal("0.006"))
        self.assertIsNot(table.income_tax_percentage_method, MISSING)
        self.assertEqual(table.futa_credit_reduction_states, ("CA",))
        self.assertEqual(table.futa_credit_reduction_rates["CA"], Decimal("0.015"))
        self.assertEqual(table.standard_withholding_and_w4_adjustments["single"], Decimal("8600"))
        self.assertNotIn("standard_withholding_and_w4_adjustments", table.missing_keys())

    def test_annual_percentage_method_matches_2026_bracket_rows(self):
        from aera.tax_rules import annual_percentage_tax
        self.assertEqual(annual_percentage_tax(Decimal("50000"), "single"), Decimal("4852.00"))
        self.assertEqual(annual_percentage_tax(Decimal("50000"), "married"), Decimal("3188.00"))
        self.assertEqual(annual_percentage_tax(Decimal("-5"), "single"), Decimal("0.00"))
        self.assertEqual(annual_percentage_tax(Decimal("43400"), "head_of_household"), Decimal("2988.00"))
        self.assertEqual(annual_percentage_tax(Decimal("52000"), "single", "checkbox"), Decimal("7025.00"))
        self.assertEqual(annual_percentage_tax(Decimal("52000"), "head_of_household", "checkbox"), Decimal("5234.00"))
        with self.assertRaises(TaxRulesError):
            annual_percentage_tax(Decimal("1"), "widowed")
        with self.assertRaises(TaxRulesError):
            annual_percentage_tax(Decimal("1"), "single", "bogus")

    def test_every_sourced_key_resolves_to_a_read_source(self):
        from aera.tax_rules import SOURCES, NO_WAGE_TAX_CONFIRMED_SOURCES, NO_WAGE_TAX_UNCONFIRMED
        table = get_year(2026)
        for field_name, keys in table.sources.items():
            for key in keys:
                self.assertIn(key, SOURCES, f"{field_name} -> {key}")
                self.assertTrue(SOURCES[key]["read_on"], key)
        for codes in NO_WAGE_TAX_CONFIRMED_SOURCES.values():
            for key in codes:
                self.assertIn(key, SOURCES)
        self.assertFalse(set(NO_WAGE_TAX_CONFIRMED_SOURCES) & set(NO_WAGE_TAX_UNCONFIRMED))

    def test_ss_wage_base_is_confirmed_from_irs_pub15_and_the_primary_ssa_source(self):
        from aera.tax_rules import SOURCES
        table = get_year(2026)
        self.assertEqual(table.ss_wage_base, Decimal("184500"))
        self.assertIn("irs_pub15_2026_full", table.sources["ss_wage_base"])
        self.assertIn("ssa_cola_2026", table.sources["ss_wage_base"])
        self.assertEqual(SOURCES["ssa_cola_2026"]["url"], "https://www.ssa.gov/oact/COLA/cbb.html")
        self.assertIn("184,500", SOURCES["ssa_cola_2026"]["note"])
        self.assertEqual(table.unconfirmed, ())

    def test_all_nine_no_wage_tax_states_are_confirmed_and_none_are_unconfirmed(self):
        from aera.tax_rules import NO_WAGE_TAX_CONFIRMED_SOURCES, NO_WAGE_TAX_UNCONFIRMED, no_wage_tax_confirmations
        expected = {"AK", "FL", "NV", "NH", "SD", "TN", "TX", "WA", "WY"}
        self.assertEqual(set(NO_WAGE_TAX_CONFIRMED_SOURCES), expected)
        self.assertEqual(NO_WAGE_TAX_UNCONFIRMED, ())
        confirmations = no_wage_tax_confirmations()
        self.assertEqual(set(confirmations), expected)
        for code, (url, read_on) in confirmations.items():
            self.assertTrue(url.startswith("https://"), code)
            self.assertEqual(read_on, "2026-12-18", code)
        for keys in NO_WAGE_TAX_CONFIRMED_SOURCES.values():
            self.assertTrue(all(k in __import__("aera.tax_rules", fromlist=["SOURCES"]).SOURCES for k in keys))

    def test_unknown_year_is_rejected(self):
        with self.assertRaises(TaxRulesError):
            get_year(1999)


if __name__ == "__main__":
    unittest.main()
