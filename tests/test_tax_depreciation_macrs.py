"""Tax depreciation by jurisdiction from IRS Publication 946 (M14).

Expected values are the worked examples in Publication 946 (2025), retrieved from
irs.gov on 2026-12-17, or are worked out by hand in the comments. Pub 946 rounds
to whole dollars; Aera keeps cents, so both appear where they differ.
"""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.assets import Asset
from aera.macrs import (PUB_946_MID_MONTH, PUB_946_MID_QUARTER, PUB_946_TABLE_A1, DepreciationError,
                        deduction_for_year, disposal_fraction, macrs_schedule, mid_quarter_test)
from aera.tax_depreciation import (MISSING, TaxAttribute, TaxDepreciationError, tax_depreciation_lines,
                                   tax_ready_report)
from aera.ui import services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


def years(schedule):
    return [row["depreciation"] for row in schedule["years"]]


def asset(asset_id, placed, cost, use="100", depreciable=True):
    return Asset(asset_id, asset_id, placed, placed, D(cost), depreciable,
                 "Wears out in use" if depreciable else "Land", D(use))


def macrs(asset_id, years_, source="2025 return worksheet", **extra):
    return TaxAttribute(asset_id, "US-federal", "MACRS", source, years_, **extra)


class TableTests(unittest.TestCase):
    def test_every_column_adds_to_100_percent(self):
        tables = [PUB_946_TABLE_A1["rates"]] + [t["rates"] for t in PUB_946_MID_QUARTER.values()] + \
            [t["rates"] for t in PUB_946_MID_MONTH.values()]
        for rates in tables:
            for key, column in rates.items():
                with self.subTest(key=key):
                    self.assertEqual(sum(D(rate) for rate in column), D("100"))

    def test_publication_examples(self):
        # Office furniture, 7-year, half-year, $10,000 in 2025: 1,429; 2,449; 1,749 ...
        self.assertEqual(years(macrs_schedule(basis="10000.00", recovery_years=7,
                                              placed_in_service_year=2025))[:3],
                         ["1429.00", "2449.00", "1749.00"])
        # Table A-7a: $100,000 nonresidential building placed in service in March: 2,033 then 2,564.
        building = macrs_schedule(basis="100000.00", recovery_years=39, placed_in_service_year=2025,
                                  convention="mid_month", placed_in_service_month=3)
        self.assertEqual(years(building)[:3], ["2033.00", "2564.00", "2564.00"])
        self.assertEqual(sum(D(v) for v in years(building)), D("100000.00"))
        # Table A-6, July: 1.667% then 3.636% of $100,000.
        rental = macrs_schedule(basis="100000.00", recovery_years="27.5", placed_in_service_year=2023,
                                convention="mid_month", placed_in_service_month=7)
        self.assertEqual(years(rental)[:2], ["1667.00", "3636.00"])
        with self.assertRaises(DepreciationError):
            macrs_schedule(basis="1.00", recovery_years=39, placed_in_service_year=2025)

    def test_disposal_examples(self):
        # $10,000 5-year property placed in service December 2, 2022 (mid-quarter, Q4):
        # 500, 3,800, 2,280; disposed of April 6, 2025: 1,368 x 37.5% = 513.
        server = macrs_schedule(basis="10000.00", recovery_years=5, placed_in_service_year=2022,
                                convention="mid_quarter", placed_in_service_month=12)
        self.assertEqual(years(server)[:3], ["500.00", "3800.00", "2280.00"])
        self.assertEqual(deduction_for_year(server, 2025, disposal_year=2025, disposal_month=4),
                         (D("513.00"), D("0.375")))
        # Residential rental placed in service July 2023, sold March 2025: 3,636 x 2.5/12 = 757.50.
        rental = macrs_schedule(basis="100000.00", recovery_years="27.5", placed_in_service_year=2023,
                                convention="mid_month", placed_in_service_month=7)
        self.assertEqual(deduction_for_year(rental, 2025, disposal_year=2025, disposal_month=3)[0],
                         D("757.50"))
        self.assertEqual(deduction_for_year(rental, 2026, disposal_year=2025, disposal_month=3)[0], D("0.00"))
        self.assertEqual(disposal_fraction("half_year", 9), D("0.5"))
        self.assertIsNone(deduction_for_year(rental, 2023, disposal_year=2023, disposal_month=9)[0])

    def test_forty_percent_test(self):
        # Pub 946 Example 2: $4,000 January, $1,000 September, $5,000 October: 50% in the
        # last quarter, more than 40%, so mid-quarter. Exactly 40% stays half-year.
        result = mid_quarter_test([("M", D("4000"), 1), ("F", D("1000"), 9), ("C", D("5000"), 10)])
        self.assertEqual((result["last_quarter_percent"], result["convention"]), ("50.00", "mid_quarter"))
        self.assertEqual(mid_quarter_test([("A", D("600"), 3), ("B", D("400"), 11)])["convention"],
                         "half_year")


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.assets = [asset("MACHINE", "2025-01-07", "4000.00"), asset("FURNITURE", "2025-09-15", "1000.00"),
                       asset("COMPUTER", "2025-10-20", "5000.00"), asset("LAND", "2025-02-01", "90000.00",
                                                                        depreciable=False)]

    def report(self, attributes, year=2025, jurisdiction="US-federal"):
        return tax_ready_report(tax_depreciation_lines(self.assets, attributes, year, jurisdiction))

    def test_mid_quarter_example_by_asset_and_year(self):
        attributes = [macrs("MACHINE", 7), macrs("FURNITURE", 7), macrs("COMPUTER", 5)]
        # 2025: machine 25.00% = 1,000; furniture 10.71% = 107.10 (Pub: $107); computer 5% = 250.
        first = self.report(attributes)
        self.assertEqual({l["asset_id"]: l["amount"] for l in first["lines"]},
                         {"MACHINE": D("1000.00"), "FURNITURE": D("107.10"), "COMPUTER": D("250.00")})
        self.assertEqual(first["total"], D("1357.10"))
        self.assertIn("irs-pub-946-2025-table-a-2", first["lines"][0]["source"])
        # 2026: 21.43% = 857.20 (Pub: $857); 25.51% = 255.10 (Pub: $255); 38% = 1,900.
        second = self.report(attributes, 2026)
        self.assertEqual(second["total"], D("3012.30"))
        # Land never gets a line.
        self.assertNotIn("LAND", [l["asset_id"] for l in first["lines"]])

    def test_declared_half_year_is_refused_and_shown_missing(self):
        attributes = [macrs("MACHINE", 7, convention="half_year"), macrs("FURNITURE", 7),
                      macrs("COMPUTER", 5)]
        report = self.report(attributes)
        self.assertEqual(report["missing"], ("MACHINE",))
        line = report["lines"][0]
        self.assertIn("mid-quarter convention applies", line["note"])

    def test_first_year_section_179_and_bonus_and_other_jurisdictions(self):
        self.assets = [asset("TRUCK", "2025-03-15", "50000.00", use="80")]
        # 50,000 x 80% = 40,000; 10,000 section 179; 40% bonus on 30,000 = 12,000;
        # 18,000 x 20% = 3,600. First year 10,000 + 12,000 + 3,600 = 25,600.
        federal = self.report([macrs("TRUCK", 5, section_179=D("10000"), bonus_percent=D("40"))])
        self.assertEqual(federal["total"], D("25600.00"))
        self.assertEqual(federal["lines"][0]["section_179"], D("10000.00"))
        # A state that doesn't follow bonus: its own attribute, 40,000 x 20% = 8,000.
        state = TaxAttribute("TRUCK", "State-X", "MACRS", "State conformity notice", 5)
        self.assertEqual(self.report([state], jurisdiction="State-X")["total"], D("8000.00"))
        # A method Aera doesn't compute, or no attribute at all, stays MISSING with a source.
        other = self.report([TaxAttribute("TRUCK", "State-Y", "other", "State-Y schedule")],
                            jurisdiction="State-Y")
        self.assertIs(other["lines"][0]["amount"], MISSING)
        none = self.report([], jurisdiction="State-Z")
        self.assertEqual(none["missing"], ("TRUCK",))
        self.assertEqual(none["lines"][0]["source"], "No tax attribute recorded")

    def test_attribute_checks(self):
        with self.assertRaises(TaxDepreciationError):
            TaxAttribute("A", "US-federal", "MACRS", "src", 6.5)
        with self.assertRaises(TaxDepreciationError):
            TaxAttribute("A", "US-federal", "MACRS", "", 5)
        with self.assertRaises(TaxDepreciationError):
            TaxAttribute("A", "US-federal", "MACRS", "src", 5, bonus_percent=D("101"))


class SavedAttributeTests(unittest.TestCase):
    def test_attributes_are_saved_per_jurisdiction_and_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            ws = services.create_company(Path(folder) / "Tax.aera", "Tax", ControlledLedgerEngine())
            services.save_asset(ws, asset("PRESS", "2025-08-01", "10000.00"))
            with self.assertRaisesRegex(ValueError, "not in this company"):
                services.save_tax_attribute(ws, macrs("NOPE", 7))
            services.save_tax_attribute(ws, macrs("PRESS", 7, convention="mid_quarter"))
            services.save_tax_attribute(ws, macrs("PRESS", 7))  # replaces the first
            services.save_tax_attribute(ws, TaxAttribute("PRESS", "State-X", "other", "State form"))
            self.assertEqual(len(services.list_tax_attributes(ws)), 2)
            report = services.tax_depreciation_report(ws, 2025, "US-federal")
            # Only asset, placed in August: half-year, 14.29% = 1,429.00.
            self.assertEqual(report["total"], D("1429.00"))
            services.delete_tax_attribute(ws, "PRESS", "State-X")
            self.assertEqual(services.tax_depreciation_report(ws, 2025, "State-X")["missing"], ("PRESS",))


if __name__ == "__main__":
    unittest.main()
