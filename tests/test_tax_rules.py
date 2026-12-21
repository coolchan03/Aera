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

    def test_ss_wage_base_is_confirmed_from_ssa_and_irs_primary_sources(self):
        from aera.tax_rules import SOURCES
        table = get_year(2026)
        self.assertEqual(table.ss_wage_base, Decimal("184500"))
        keys = table.sources["ss_wage_base"]
        self.assertIn("ssa_2026_cola_factsheet", keys)
        self.assertIn("ssa_federal_register_2026_19763", keys)
        self.assertIn("irs_pub15_2026_reread", keys)
        self.assertEqual(SOURCES["ssa_2026_cola_factsheet"]["read_on"], "2026-12-21")
        self.assertEqual(SOURCES["ssa_federal_register_2026_19763"]["read_on"], "2026-12-21")
        # The older cbb.html attempt still records the HTTP 403; it is not used as a source.
        self.assertIn("403", SOURCES["ssa_cola_2026"]["note"])
        self.assertNotIn("ssa_cola_2026", keys)

    def test_2026_federal_values_use_only_primary_sources_reread_on_2026_12_21(self):
        from aera.tax_rules import SOURCES
        table = get_year(2026)
        primary = ("https://www.irs.gov/", "https://www.ssa.gov/", "https://www.federalregister.gov/")
        for field_name, keys in table.sources.items():
            for key in keys:
                self.assertIn(key, SOURCES, f"{field_name} -> {key}")
                url = SOURCES[key]["url"]
                self.assertTrue(url.startswith(primary), f"{field_name} -> {key}: {url}")
        self.assertIn("irs_pub15_2026_reread", table.sources["futa_gross_rate"])
        self.assertIn("irs_pub15_2026_reread", table.sources["futa_wage_base"])
        self.assertIn("irs_i940_2026_reread", table.sources["futa_net_rate"])
        self.assertIn("irs_p15t_2026_annual_tables_reread", table.sources["income_tax_percentage_method"])
        self.assertIn("irs_p15t_2026_annual_tables_reread", table.sources["standard_withholding_and_w4_adjustments"])
        self.assertNotIn("paychex_futa_2026", SOURCES)

    def test_all_nine_no_wage_tax_states_are_confirmed_from_state_primary_sources(self):
        from aera.tax_rules import SOURCES, NO_WAGE_TAX_CONFIRMED_SOURCES, NO_WAGE_TAX_UNCONFIRMED
        from aera.payroll_v1 import NO_WAGE_INCOME_TAX_STATES
        self.assertEqual(NO_WAGE_TAX_UNCONFIRMED, ())
        self.assertEqual(set(NO_WAGE_TAX_CONFIRMED_SOURCES), set(NO_WAGE_INCOME_TAX_STATES))
        for code in ("AK", "FL", "NH", "NV", "SD", "TN", "TX", "WA", "WY"):
            with self.subTest(state=code):
                keys = NO_WAGE_TAX_CONFIRMED_SOURCES[code]
                self.assertTrue(keys, code)
                for key in keys:
                    self.assertIn(key, SOURCES)
                    source = SOURCES[key]
                    self.assertTrue(source["read_on"], key)
                    self.assertTrue(source["url"].startswith("https://"), key)
                    if code in ("AK", "NH", "TN", "WA", "WY"):
                        self.assertEqual(source["read_on"], "2026-12-21", key)
                        self.assertIn(".gov/", source["url"], key)
        self.assertEqual(set(NO_WAGE_TAX_CONFIRMED_SOURCES["AK"]), {"ak_dor_personal_income"})
        self.assertEqual(set(NO_WAGE_TAX_CONFIRMED_SOURCES["NH"]), {"nh_dra_interest_dividends"})
        self.assertEqual(set(NO_WAGE_TAX_CONFIRMED_SOURCES["TN"]), {"tn_dor_gen34"})
        self.assertEqual(set(NO_WAGE_TAX_CONFIRMED_SOURCES["WA"]), {"wa_dor_income_tax"})
        self.assertEqual(set(NO_WAGE_TAX_CONFIRMED_SOURCES["WY"]), {"wy_leg_tax_structure_2025"})

    def test_unknown_year_is_rejected(self):
        with self.assertRaises(TaxRulesError):
            get_year(1999)


if __name__ == "__main__":
    unittest.main()
