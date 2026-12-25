"""Land and building split, the repairs-as-capital review and recorded market values (M14).
Figures are worked out by hand in the comments."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.assets import Asset, AssetError, review_repair, split_purchase_price
from aera.ui import services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class PureTests(unittest.TestCase):
    def test_purchase_price_split(self):
        # 500,000 price; assessment land 60,000, building 240,000: building 80% = 400,000; land 100,000.
        self.assertEqual(split_purchase_price("500000.00", "60000", "240000"), (D("100000.00"), D("400000.00")))
        # 100,000 split 2 : 1: building 33,333.33, land takes the rest, 66,666.67.
        self.assertEqual(split_purchase_price("100000.00", "2", "1"), (D("66666.67"), D("33333.33")))
        with self.assertRaises(AssetError):
            split_purchase_price("1", "1", "0")

    def test_repair_review(self):
        self.assertEqual(review_repair("2500.00")["status"], "expense")
        over = review_repair("2500.01")
        self.assertEqual(over["status"], "review")
        self.assertIn("over the 2500 de minimis limit", over["warnings"][0])
        self.assertEqual(review_repair("4800.00", has_applicable_financial_statement=True)["status"], "expense")
        roof = review_repair("900.00", betterment=True)
        self.assertEqual(roof["status"], "review")
        self.assertIn("betterment", roof["warnings"][0])
        self.assertIn("Routine maintenance", review_repair("9000", routine_maintenance=True)["warnings"][-1])
        self.assertIn("1.263(a)-3", review_repair("1")["sources"]["improvements"])
        with self.assertRaises(AssetError):
            review_repair("-1")


class SavedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "Assets.aera", "Assets", ControlledLedgerEngine())

    def test_property_purchase_becomes_land_and_building(self):
        land, building = services.add_real_property(
            self.ws, land_id="LAND-1", building_id="BLDG-1", description="12 Elm St",
            acquisition_date="2026-02-01", placed_in_service="2026-02-01", total_cost="500000.00",
            land_value="60000", building_value="240000", allocation_basis="2026 county assessment")
        self.assertEqual((land.cost, land.depreciable, building.cost, building.depreciable),
                         (D("100000.00"), False, D("400000.00"), True))
        self.assertIn("not depreciable", land.depreciable_reason)
        self.assertEqual(len(services.list_assets(self.ws)), 2)
        with self.assertRaisesRegex(ValueError, "new asset ID"):
            services.add_real_property(self.ws, land_id="LAND-1", building_id="B2", description="x",
                                       acquisition_date="2026-02-01", placed_in_service="2026-02-01",
                                       total_cost="1", land_value="1", building_value="1", allocation_basis="a")

    def test_market_value_history_lists_the_newest_date_first(self):
        from aera.assets import list_market_values
        from aera.storage import CompanyStore
        services.save_asset(self.ws, Asset("TRUCK", "Synthetic truck", "2026-01-05", "2026-01-05", D("2500.00"),
                                           True, "Wears out", D("100")))
        services.record_market_value(self.ws, "TRUCK", as_of="2026-03-31", value="2700.00", source="dealer",
                                     provider="manual")
        services.record_market_value(self.ws, "TRUCK", as_of="2026-06-30", value="3100.00", source="report",
                                     provider="appraiser")
        rows = list_market_values(CompanyStore(self.ws.path))
        self.assertEqual([(r["asset_id"], r["as_of"], r["value"], r["provider"], r["source"]) for r in rows],
                         [("TRUCK", "2026-06-30", "3100.00", "appraiser", "report"),
                          ("TRUCK", "2026-03-31", "2700.00", "manual", "dealer")])

    def test_market_values_from_a_named_provider(self):
        for asset_id in ("TRUCK", "LATHE"):
            services.save_asset(self.ws, Asset(asset_id, asset_id, "2026-01-05", "2026-01-05", D("2500.00"), True,
                                               "Wears out", D("100")))

        class Quotes:
            name = "synthetic quotes"

            def quote(self, asset, on):
                return {"value": "3100.00", "source": f"quote {on}"} if asset.asset_id == "TRUCK" else None

        result = services.refresh_market_values(self.ws, Quotes(), "2026-06-30")
        self.assertEqual((len(result["recorded"]), result["no_quote"]), (1, ["LATHE"]))
        services.record_market_value(self.ws, "TRUCK", as_of="2026-09-30", value="2900.00", source="dealer",
                                     provider="manual")
        report = {r["asset_id"]: r for r in services.market_value_report(self.ws, "2026-07-31")}
        self.assertEqual((report["TRUCK"]["market_value"], report["TRUCK"]["as_of"]), (D("3100.00"), "2026-06-30"))
        self.assertIsNone(report["LATHE"]["market_value"])
        later = {r["asset_id"]: r for r in services.market_value_report(self.ws, "2026-12-31")}
        self.assertEqual(later["TRUCK"]["market_value"], D("2900.00"))
        with self.assertRaisesRegex(ValueError, "before the asset was acquired"):
            services.record_market_value(self.ws, "TRUCK", as_of="2025-01-01", value="1", source="s", provider="p")


if __name__ == "__main__":
    unittest.main()
