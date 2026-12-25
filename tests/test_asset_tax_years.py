"""Year-by-year tax schedule for one asset, as used by the book-versus-tax screen."""
import unittest
from decimal import Decimal as D

from aera.assets import Asset
from aera.tax_depreciation import TaxAttribute, asset_tax_years, tax_depreciation_lines, tax_ready_report


def asset(asset_id, placed, cost, use="100", depreciable=True):
    return Asset(asset_id, asset_id, placed, placed, D(cost), depreciable,
                 "Wears out in use" if depreciable else "Land", D(use))


def macrs(asset_id, years_, source="2025 return worksheet", **extra):
    return TaxAttribute(asset_id, "US-federal", "MACRS", source, years_, **extra)


class AssetTaxYearsTests(unittest.TestCase):
    def setUp(self):
        # Same facts as the publication example in test_tax_depreciation_macrs: the mid-quarter
        # convention applies to all three assets placed in service in 2025.
        self.assets = [asset("MACHINE", "2025-01-07", "4000.00"), asset("FURNITURE", "2025-09-15", "1000.00"),
                       asset("COMPUTER", "2025-10-20", "5000.00")]
        self.attributes = [macrs("MACHINE", 7), macrs("FURNITURE", 7), macrs("COMPUTER", 5)]

    def test_every_year_matches_the_tax_report_lines(self):
        result = asset_tax_years(self.assets[0], self.attributes[0], self.attributes, self.assets)
        self.assertEqual(result["missing"], "")
        self.assertEqual([row["tax_year"] for row in result["years"]], list(range(2025, 2033)))
        for row in result["years"]:
            report = tax_ready_report(tax_depreciation_lines(self.assets, self.attributes, row["tax_year"],
                                                             "US-federal"))
            line = next(l for l in report["lines"] if l["asset_id"] == "MACHINE")
            self.assertEqual(row["amount"], line["amount"], row["tax_year"])
            self.assertEqual(result["source"], line["source"])
        # 2025: 25.00% of 4,000 = 1,000; 2026: 21.43% = 857.20.
        self.assertEqual([row["amount"] for row in result["years"][:2]], [D("1000.00"), D("857.20")])
        self.assertEqual(sum(row["amount"] for row in result["years"]), D("4000.00"))

    def test_a_year_after_the_recovery_period_is_zero(self):
        result = asset_tax_years(self.assets[0], self.attributes[0], self.attributes, self.assets,
                                 first_year=2035, last_year=2035)
        self.assertEqual(result["years"][0]["amount"], D("0.00"))

    def test_disposal_year_uses_the_part_year_and_later_years_are_zero(self):
        disposed = macrs("COMPUTER", 5, disposed_on="2027-04-06")
        attributes = [disposed if a.asset_id == "COMPUTER" else a for a in self.attributes]
        result = asset_tax_years(self.assets[2], disposed, attributes, self.assets)
        by_year = {row["tax_year"]: row for row in result["years"]}
        # 5,000 five-year property, Q4 mid-quarter: 5% = 250; 38% = 1,900; 22.8% = 1,140.
        # April 2027 is 37.5% of the third year: 1,140 x 37.5% = 427.50; later years are zero.
        self.assertEqual([by_year[year]["amount"] for year in (2025, 2026, 2027)],
                         [D("250.00"), D("1900.00"), D("427.50")])
        self.assertEqual(by_year[2027]["note"], "MACRS mid-quarter; year of disposal, 0.375 of a year")
        self.assertEqual(by_year[2028]["amount"], D("0.00"))

    def test_a_disposal_in_the_first_year_stays_missing(self):
        attribute = macrs("MACHINE", 7, disposed_on="2025-09-01")
        result = asset_tax_years(self.assets[0], attribute, [attribute], self.assets[:1])
        first = result["years"][0]
        self.assertIsNone(first["amount"])
        self.assertIn("review by hand", first["note"])

    def test_unsupported_method_or_bad_convention_is_missing_not_guessed(self):
        other = TaxAttribute("MACHINE", "State-X", "other", "State schedule")
        result = asset_tax_years(self.assets[0], other, [other], self.assets[:1])
        self.assertEqual(result["years"], ())
        self.assertIn("MACRS only", result["missing"])
        wrong = macrs("MACHINE", 7, convention="half_year")
        result = asset_tax_years(self.assets[0], wrong, [wrong, self.attributes[1], self.attributes[2]], self.assets)
        self.assertEqual(result["years"], ())
        self.assertIn("mid-quarter convention applies", result["missing"])


if __name__ == "__main__":
    unittest.main()
