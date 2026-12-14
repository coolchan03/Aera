"""Fixed asset register: land splits, book depreciation, tax schedules, values."""
from datetime import date
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from aera.assets import (Asset, AssetRegister, RealPropertyGroup, TaxSchedule, Valuation,
                         asset_from_dict, depreciation_for_period, depreciation_schedule,
                         latest_value, needs_land_split, quote_securities, split_real_property,
                         tax_depreciation_for_year, tax_schedule_from_dict, valuation_request)
from aera.storage import CompanyStore, RevisionConflict

COMPANY = "22222222-2222-4222-8222-222222222222"
META = {"company_id": COMPANY, "name": "Synthetic assets", "currency": "USD", "fraction": 100}
D = date


def building(**overrides):
    values = dict(asset_id="bldg", name="Office building", kind="building",
                  acquired_on=D(2026, 1, 15), cost="100000.00", group_id="main-st",
                  placed_in_service=D(2026, 1, 15), useful_life_months=468)
    values.update(overrides)
    return Asset(**values)


def _runtime():
    root = Path(__file__).resolve().parents[1] / ".runtime"
    root.mkdir(exist_ok=True)
    return root


class AssetValidationTests(unittest.TestCase):
    def test_land_refuses_a_useful_life_and_is_never_depreciated(self):
        with self.assertRaisesRegex(ValueError, "Land is never depreciated"):
            Asset("lot", "Lot", "land", D(2026, 1, 1), "50000.00", useful_life_months=360)
        land = Asset("lot", "Lot", "land", D(2026, 1, 1), "50000.00", placed_in_service=D(2026, 1, 1))
        self.assertFalse(land.depreciable)
        with self.assertRaisesRegex(ValueError, "Land is never depreciated"):
            depreciation_schedule(land, D(2030, 1, 1))
        with self.assertRaisesRegex(ValueError, "Salvage"):
            Asset("lot", "Lot", "land", D(2026, 1, 1), "50000.00", salvage="1.00")

    def test_securities_are_not_depreciated(self):
        with self.assertRaisesRegex(ValueError, "not depreciated"):
            Asset("fund", "Index fund", "security", D(2026, 1, 1), "1000.00", useful_life_months=12)

    def test_money_must_be_exact(self):
        for bad in (1000.0, True, "12.345", "abc", "NaN"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                building(cost=bad)
        with self.assertRaisesRegex(ValueError, "floating-point"):
            building(cost=100000.0)
        self.assertEqual(building(cost=Fraction(1, 4)).cost, Fraction(1, 4))

    def test_other_validation(self):
        cases = [dict(kind="castle"), dict(name=" "), dict(asset_id="bad id"),
                 dict(acquired_on="2026-01-01"), dict(useful_life_months=0),
                 dict(useful_life_months=True), dict(salvage="100000.01"), dict(cost="-1.00"),
                 dict(placed_in_service=D(2026, 1, 1)), dict(disposed_on=D(2026, 1, 1)),
                 dict(method="declining_balance")]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                building(**case)

    def test_dict_round_trip(self):
        asset = building(salvage="500.00", disposed_on=D(2030, 6, 1), notes="Roof 2026")
        self.assertEqual(asset_from_dict(asset.as_dict()), asset)
        self.assertEqual(asset.as_dict()["cost"], "100000.00")


class LandSplitTests(unittest.TestCase):
    def test_split_adds_to_exactly_the_total_with_the_cent_on_the_building(self):
        # 100,000.01 x 0.5 = 50,000.005: land rounds down to 50,000.00 and the
        # building takes 50,000.01, so the two add to exactly 100,000.01.
        land, bldg = split_real_property("main-st", "12 Main St", "100000.01", "0.5",
                                         acquired_on=D(2026, 1, 15))
        self.assertEqual((land.cost, bldg.cost), (Fraction("50000.00"), Fraction("50000.01")))
        self.assertEqual(land.cost + bldg.cost, Fraction("100000.01"))
        self.assertEqual((land.kind, bldg.kind), ("land", "building"))
        self.assertEqual(land.group_id, bldg.group_id)
        self.assertIsNone(land.useful_life_months)
        self.assertEqual(bldg.useful_life_months, 468)

    def test_tax_roll_ratio_is_proposed(self):
        # Roll: land 60,000 / (60,000 + 180,000) = 0.25 -> 75,000 of 300,000.
        land, bldg = split_real_property("rental", "Rental house", "300000.00",
                                         tax_roll_land="60000.00",
                                         tax_roll_improvements="180000.00",
                                         acquired_on=D(2026, 2, 1), useful_life_months=330)
        self.assertEqual((land.cost, bldg.cost), (Fraction(75000), Fraction(225000)))
        self.assertIn("tax roll", land.notes)
        self.assertEqual(bldg.useful_life_months, 330)
        # Roll ratio 1/3 of 100,000.00 = 33,333.333...: land 33,333.33, building 66,666.67.
        land, bldg = split_real_property("p2", "Shop", "100000.00", tax_roll_land="100000.00",
                                         tax_roll_improvements="200000.00", acquired_on=D(2026, 1, 1))
        self.assertEqual((land.cost, bldg.cost), (Fraction("33333.33"), Fraction("66666.67")))

    def test_missing_split_raises_and_explains(self):
        with self.assertRaisesRegex(ValueError, "land is not depreciable"):
            split_real_property("p", "Warehouse", "500000.00", acquired_on=D(2026, 1, 1))
        with self.assertRaisesRegex(ValueError, "only one"):
            split_real_property("p", "Warehouse", "500000.00", "0.2", tax_roll_land="1.00",
                                tax_roll_improvements="1.00", acquired_on=D(2026, 1, 1))
        with self.assertRaisesRegex(ValueError, "both"):
            split_real_property("p", "Warehouse", "500000.00", tax_roll_land="1.00",
                                acquired_on=D(2026, 1, 1))
        with self.assertRaises(ValueError):
            split_real_property("p", "Warehouse", "500000.00", "1.5", acquired_on=D(2026, 1, 1))

    def test_land_cost_entered_as_an_amount(self):
        land, bldg = split_real_property("p", "Lot and shed", "80000.00", land_cost="30000.00",
                                         acquired_on=D(2026, 1, 1))
        self.assertEqual((land.cost, bldg.cost), (Fraction(30000), Fraction(50000)))

    def test_needs_land_split_prompts(self):
        lone_building = building(asset_id="b1", group_id="")
        house = Asset("h1", "Rental house on Elm", "other", D(2026, 1, 1), "200000.00")
        truck = Asset("t1", "Delivery truck", "vehicle", D(2026, 1, 1), "40000.00")
        land, split_bldg = split_real_property("oak", "Oak St", "100000.00", "0.3",
                                               acquired_on=D(2026, 1, 1))
        prompts = needs_land_split([lone_building, house, truck, land, split_bldg])
        self.assertEqual([p["asset_id"] for p in prompts], ["b1", "h1"])
        self.assertIn("land is not depreciable", prompts[0]["message"])
        self.assertIn("same property group", prompts[1]["message"])


class BookDepreciationTests(unittest.TestCase):
    def test_straight_line_hand_checked(self):
        # 100,000.00 over 468 months = 213.675213... a month, shown as 213.68.
        # Jan-Dec 2026 (full month from January): 12 x 213.68 = 2,564.16
        # (exact 12 x 100,000 / 468 = 2,564.1025...).
        schedule = depreciation_schedule(building(), D(2026, 12, 31))
        self.assertEqual(schedule.monthly, Fraction(100000, 468))
        self.assertEqual(len(schedule.rows), 12)
        self.assertEqual({row.amount for row in schedule.rows}, {Fraction("213.68")})
        self.assertEqual(schedule.total, Fraction("2564.16"))
        self.assertEqual(schedule.exact_total, Fraction(1200000, 468))
        self.assertEqual(schedule.rows[0].period_end, D(2026, 1, 31))
        self.assertEqual(schedule.rows[-1].book_value, Fraction("97435.84"))
        # A month counts only once its last day has passed.
        self.assertEqual(len(depreciation_schedule(building(), D(2026, 12, 30)).rows), 11)

    def test_full_life_puts_the_rounding_in_the_final_month(self):
        # 467 x 213.68 = 99,788.56, so the 468th month is 100,000 - 99,788.56 = 211.44.
        schedule = depreciation_schedule(building(), D(2100, 1, 1))
        self.assertEqual(len(schedule.rows), 468)
        self.assertEqual(schedule.rows[-2].amount, Fraction("213.68"))
        self.assertEqual(schedule.rows[-1].amount, Fraction("211.44"))
        self.assertEqual(schedule.rows[-1].period_end, D(2064, 12, 31))
        self.assertEqual(schedule.total, Fraction(100000))
        self.assertEqual(schedule.rows[-1].book_value, 0)

    def test_mid_month_convention(self):
        # Half a month first (106.837... -> 106.84), 467 full months, half a month last.
        schedule = depreciation_schedule(building(), D(2100, 1, 1), "mid_month")
        self.assertEqual(len(schedule.rows), 469)
        self.assertEqual(schedule.rows[0].amount, Fraction("106.84"))
        self.assertEqual(schedule.rows[-1].period_end, D(2065, 1, 31))
        self.assertEqual(schedule.total, Fraction(100000))
        with self.assertRaises(ValueError):
            depreciation_schedule(building(), D(2100, 1, 1), "half_year")

    def test_salvage_floor(self):
        # (10,000 - 1,000) / 60 = 150.00 a month; book value stops at 1,000.00.
        asset = Asset("van", "Van", "vehicle", D(2026, 3, 1), "10000.00", placed_in_service=D(2026, 3, 1),
                      useful_life_months=60, salvage="1000.00")
        schedule = depreciation_schedule(asset, D(2040, 1, 1))
        self.assertEqual(len(schedule.rows), 60)
        self.assertEqual(schedule.rows[-1].period_end, D(2031, 2, 28))
        self.assertEqual(schedule.rows[-1].book_value, Fraction(1000))
        self.assertTrue(all(row.book_value >= 1000 for row in schedule.rows))

    def test_disposal_stops_depreciation(self):
        # In service January, disposed April 10: full-month takes January to March.
        # Exact 3 x 213.675213... = 641.0256 -> 641.03, so March is 641.03 - 427.36 = 213.67.
        asset = building(acquired_on=D(2026, 1, 1), placed_in_service=D(2026, 1, 1),
                         disposed_on=D(2026, 4, 10))
        schedule = depreciation_schedule(asset, D(2030, 12, 31))
        self.assertEqual([r.amount for r in schedule.rows],
                         [Fraction("213.68"), Fraction("213.68"), Fraction("213.67")])
        self.assertEqual(schedule.total, Fraction("641.03"))
        # Mid-month: half of January and half of April; same exact total.
        mid = depreciation_schedule(asset, D(2030, 12, 31), "mid_month")
        self.assertEqual(mid.rows[-1].period_end, D(2026, 4, 30))
        self.assertEqual(mid.rows[-1].amount, Fraction("106.83"))
        self.assertEqual(mid.total, Fraction("641.03"))

    def test_rounded_months_always_add_to_the_rounded_total(self):
        from aera.inventory import round_cents
        for cost, salvage, life in (("100000.00", "0", 468), ("12345.67", "345.67", 37),
                                    ("999.99", "0.01", 7), ("2.34", "0", 468), ("1.00", "0", 330)):
            for convention in ("full_month", "mid_month"):
                for disposed in (None, D(2027, 5, 20)):
                    asset = building(cost=cost, salvage=salvage, useful_life_months=life,
                                     disposed_on=disposed)
                    schedule = depreciation_schedule(asset, D(2200, 1, 1), convention)
                    with self.subTest(cost=cost, life=life, convention=convention, disposed=disposed):
                        self.assertEqual(schedule.total, round_cents(schedule.exact_total))
                        self.assertTrue(all(row.amount >= 0 for row in schedule.rows))
                        if disposed is None:
                            self.assertEqual(schedule.total, asset.cost - asset.salvage)

    def test_period_totals_and_missing(self):
        # Building 213.68 x 12 = 2,564.16; van 150.00 x 10 (March-December) = 1,500.00.
        van = Asset("van", "Van", "vehicle", D(2026, 3, 1), "10000.00",
                    placed_in_service=D(2026, 3, 1), useful_life_months=60, salvage="1000.00")
        lot = Asset("lot", "Lot", "land", D(2026, 1, 1), "50000.00")
        desk = Asset("desk", "Desk", "furniture", D(2026, 1, 1), "800.00")
        result = depreciation_for_period([building(), van, lot, desk], D(2026, 1, 1), D(2026, 12, 31))
        self.assertEqual(result.per_asset, {"bldg": Fraction("2564.16"), "van": Fraction(1500)})
        self.assertEqual(result.total, Fraction("4064.16"))
        self.assertEqual(result.not_depreciated, ["lot"])
        self.assertEqual([m["asset_id"] for m in result.missing], ["desk"])
        self.assertIn("useful life", result.missing[0]["message"])
        self.assertEqual(result.as_dict()["total"], "4064.16")
        with self.assertRaises(ValueError):
            depreciation_for_period([building(), building()], D(2026, 1, 1), D(2026, 12, 31))


class TaxScheduleTests(unittest.TestCase):
    def test_missing_list_instead_of_invented_figures(self):
        van = Asset("van", "Van", "vehicle", D(2025, 3, 1), "10000.00", placed_in_service=D(2025, 3, 1))
        lot = Asset("lot", "Lot", "land", D(2026, 1, 1), "50000.00")
        sold = Asset("old", "Old press", "equipment", D(2020, 1, 1), "5000.00",
                     disposed_on=D(2025, 6, 1))
        schedules = [TaxSchedule("bldg", {2026: "2461.00", 2027: "2564.00"}),
                     TaxSchedule("van", {2025: "2000.00"})]
        result = tax_depreciation_for_year(schedules, 2026, [building(), van, lot, sold])
        self.assertEqual(result.total, Fraction(2461))
        self.assertEqual(result.missing, ["van"])
        self.assertFalse(result.complete)
        self.assertEqual(tax_depreciation_for_year(schedules, 2025, [building(), van, sold]).missing,
                         ["old"])

    def test_schedule_validation_and_round_trip(self):
        schedule = TaxSchedule("van", {2026: "100.00", 2025: "0"})
        self.assertEqual(list(schedule.amounts), [2025, 2026])
        self.assertEqual(tax_schedule_from_dict(schedule.as_dict()), schedule)
        for bad in ({"2026": "1.00"}, {2026: 1.0}, {2026: "-1.00"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                TaxSchedule("van", bad)


class ValuationTests(unittest.TestCase):
    def test_ai_valuation_is_ignored_until_accepted(self):
        manual = Valuation("van", D(2026, 1, 31), "30000.00", "manual")
        research = Valuation("van", D(2026, 6, 30), "27500.00", "ai_research", "listing sites")
        self.assertEqual(research.status, "proposed")
        self.assertEqual(latest_value("van", [manual, research], D(2026, 12, 31)), manual)
        with self.assertRaisesRegex(ValueError, "named person"):
            Valuation("van", D(2026, 6, 30), "27500.00", "ai_research", status="accepted")
        accepted = Valuation("van", D(2026, 6, 30), "27500.00", "ai_research", status="accepted",
                             accepted_by="owner")
        self.assertEqual(latest_value("van", [manual, accepted], D(2026, 12, 31)), accepted)
        self.assertEqual(latest_value("van", [manual, accepted], D(2026, 3, 1)), manual)
        self.assertIsNone(latest_value("van", [manual], D(2025, 1, 1)))

    def test_stock_quote_with_injected_fetch(self):
        fund = Asset("fund", "Index fund", "security", D(2026, 1, 1), "1000.00", symbol="IDX")
        asked = []

        def fetch(symbol):
            asked.append(symbol)
            return "412.375"

        values = quote_securities([fund], {"fund": "10.5"}, fetch, D(2026, 12, 11))
        self.assertEqual(asked, ["IDX"])
        self.assertEqual(values[0].value, Fraction("4329.9375"))   # 10.5 x 412.375
        self.assertEqual((values[0].source, values[0].status), ("stock_quote", "accepted"))
        for price in (412.375, 0, "-1", True):
            with self.subTest(price=price), self.assertRaises(ValueError):
                quote_securities([fund], {"fund": "1"}, lambda s, p=price: p, D(2026, 12, 11))
        with self.assertRaises(ValueError):
            quote_securities([fund], {"fund": 1.5}, fetch, D(2026, 12, 11))
        with self.assertRaises(ValueError):
            quote_securities([building()], {"bldg": "1"}, fetch, D(2026, 12, 11))

    def test_float_values_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "floating-point"):
            Valuation("van", D(2026, 1, 31), 30000.0, "manual")
        with self.assertRaises(ValueError):
            Valuation("van", D(2026, 1, 31), "100", "rumor")

    def test_valuation_requests_describe_but_never_fetch(self):
        van = Asset("van", "2022 cargo van", "vehicle", D(2026, 1, 1), "30000.00")
        request = valuation_request(van)
        self.assertEqual(request["evidence"], "vehicle_listing")
        self.assertEqual(request["record_as"], {"source": "ai_research", "status": "proposed"})
        group = RealPropertyGroup("main-st", "12 Main St", address="12 Main St", parcel_id="001-002")
        request = valuation_request(building(), group)
        self.assertEqual(request["evidence"], "tax_roll")
        self.assertEqual(request["details"]["parcel_id"], "001-002")
        with self.assertRaisesRegex(ValueError, "address or parcel"):
            valuation_request(building())
        with self.assertRaises(ValueError):
            valuation_request(Asset("d", "Desk", "furniture", D(2026, 1, 1), "1.00"))


class RegisterStorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="assets-", dir=_runtime())
        self.addCleanup(tmp.cleanup)
        self.store = CompanyStore.create(Path(tmp.name) / "assets.aera", META, b"opaque native fixture")
        self.register = AssetRegister(self.store)

    def test_round_trip_with_revisions(self):
        land, bldg = split_real_property("main-st", "12 Main St", "250000.00", "0.2",
                                         acquired_on=D(2026, 1, 15), placed_in_service=D(2026, 1, 15))
        group = RealPropertyGroup("main-st", "12 Main St", "12 Main St", "001-002")
        self.assertEqual(self.register.save_group(group, expected_revision=0, actor="t"), 1)
        for asset in (land, bldg):
            self.assertEqual(self.register.save_asset(asset, expected_revision=0, actor="t"), 1)
        with self.assertRaises(RevisionConflict):
            self.register.save_asset(bldg, expected_revision=0, actor="t")
        self.assertEqual(sorted(self.register.assets(), key=lambda a: a.asset_id), [bldg, land])
        self.assertEqual(self.register.groups(), [group])
        self.assertEqual(self.register.get_asset(bldg.asset_id), (bldg, 1))
        schedule = TaxSchedule(bldg.asset_id, {2026: "4914.00"})
        self.register.save_tax_schedule(schedule, expected_revision=0, actor="t")
        self.assertEqual(self.register.tax_schedules(), [schedule])
        self.assertEqual(needs_land_split(self.register.assets()), [])

    def test_valuations_are_append_only_and_accepted_by_event(self):
        van = Asset("van", "Van", "vehicle", D(2026, 1, 1), "30000.00")
        self.register.save_asset(van, expected_revision=0, actor="t")
        manual = self.register.record_valuation(Valuation("van", D(2026, 1, 31), "30000.00", "manual"),
                                                actor="owner")
        proposed = self.register.record_valuation(
            Valuation("van", D(2026, 6, 30), "27500.00", "ai_research", "listing sites"),
            actor="assistant")
        self.assertTrue(proposed.valuation_id)
        values = self.register.valuations("van")
        self.assertEqual(latest_value("van", values, D(2026, 12, 31)), manual)
        accepted = self.register.accept_valuation("van", proposed.valuation_id, actor="owner")
        self.assertEqual((accepted.status, accepted.accepted_by), ("accepted", "owner"))
        values = self.register.valuations("van")
        self.assertEqual(latest_value("van", values, D(2026, 12, 31)).value, Fraction(27500))
        history = self.store.list_history("asset_valuation", "van")
        self.assertEqual([h["payload"]["event"] for h in history], ["recorded", "recorded", "accepted"])
        self.assertEqual(history[1]["payload"]["valuation"]["status"], "proposed")
        with self.assertRaisesRegex(ValueError, "already accepted"):
            self.register.accept_valuation("van", proposed.valuation_id, actor="owner")
        with self.assertRaises(ValueError):
            self.register.record_valuation(Valuation("ghost", D(2026, 1, 1), "1", "manual"), actor="t")
        with self.assertRaises(ValueError):
            self.register.record_valuation(
                Valuation("van", D(2026, 6, 30), "1", "ai_research", status="accepted",
                          accepted_by="assistant"), actor="assistant")

    def test_same_valuation_id_on_two_assets_never_collides(self):
        for asset_id in ("a", "b"):
            self.register.save_asset(Asset(asset_id, f"Asset {asset_id}", "vehicle", D(2026, 1, 1),
                                           "10000.00"), expected_revision=0, actor="t")
        a = self.register.record_valuation(
            Valuation("a", D(2026, 6, 30), "9000.00", "ai_research", "listing sites", valuation_id="v1"),
            actor="assistant")
        b = self.register.record_valuation(
            Valuation("b", D(2026, 6, 30), "8000.00", "ai_research", "listing sites", valuation_id="v1"),
            actor="assistant")
        values = self.register.valuations()
        self.assertEqual(sorted((v.asset_id, v.valuation_id, v.status) for v in values),
                         [("a", "v1", "proposed"), ("b", "v1", "proposed")])
        accepted = self.register.accept_valuation("b", "v1", actor="owner")
        self.assertEqual((accepted.asset_id, accepted.value), ("b", Fraction(8000)))
        found = {v.asset_id: v for v in self.register.valuations()}
        self.assertEqual(found["a"], a)
        self.assertEqual((found["b"].status, found["b"].accepted_by), ("accepted", "owner"))
        self.assertEqual(found["a"].status, "proposed")
        self.assertEqual(self.register.valuations("a"), [a])
        self.assertEqual(latest_value("a", self.register.valuations(), D(2026, 12, 31)), None)
        self.assertEqual(b.status, "proposed")
        # The id is still unique within one asset, and acceptance stays per asset.
        with self.assertRaisesRegex(ValueError, "already recorded"):
            self.register.record_valuation(Valuation("a", D(2026, 7, 1), "1", "manual", valuation_id="v1"),
                                           actor="t")
        with self.assertRaisesRegex(ValueError, "not found for this asset"):
            self.register.accept_valuation("a", "v2", actor="owner")


if __name__ == "__main__":
    unittest.main()
