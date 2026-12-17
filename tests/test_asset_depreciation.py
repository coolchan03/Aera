"""Book depreciation, its ledger tie-out, disposal at book value and federal/state
tax schedules kept apart from the books (M14.01-M14.03).

Expected values are worked out by hand in the comments; the MACRS figures come
from IRS Publication 946 (2025), Table A-1 and its office furniture example.
"""
from contextlib import closing
from dataclasses import asdict
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from aera.assets_mileage import AssetRegister, SQLiteAssetStore, ValidationError
from aera.depreciation import DepreciationError, PUB_946_TABLE_A1, macrs_schedule

TRUCK = "11111111-1111-4111-8111-111111111111"
LIFT = "22222222-2222-4222-8222-222222222222"
LAND = "33333333-3333-4333-8333-333333333333"


def register_with_truck(company_id=None):
    register = AssetRegister("fleet", company_id=company_id)
    register.add_asset(asset_id=TRUCK, acquisition_date=date(2026, 3, 10),
                       placed_in_service_date=date(2026, 3, 15), depreciable=True,
                       classification_reason=None, cost="36000.00", business_use_percent="100",
                       source_record_ids=("truck-invoice",))
    # (36,000 - 6,000 salvage) / 60 months = 500.00 a month from March 2026.
    register.set_book_policy(TRUCK, useful_life_months=60, salvage_value="6000.00",
                             source_record_ids=("truck-policy",))
    # The lift gate costs 1,200 over its own 24 months = 50.00 a month from July.
    register.add_improvement(TRUCK, improvement_id=LIFT, placed_on=date(2026, 7, 10),
                             cost="1200.00", useful_life_months=24,
                             source_record_ids=("lift-invoice",))
    return register


class BookDepreciationTests(unittest.TestCase):
    def test_each_component_starts_in_its_own_month(self):
        register = register_with_truck()
        schedule = register.book_schedule(TRUCK, date(2026, 12, 31))
        self.assertEqual([row["depreciation"] for row in schedule],
                         ["500.00"] * 4 + ["550.00"] * 6)
        # March to December is 10 months of 500.00 plus July to December, 6 x 50.00.
        self.assertEqual(schedule[-1]["accumulated"], "5300.00")

    def test_book_entries_close_on_a_month_end_after_a_policy(self):
        register = register_with_truck()
        with self.assertRaisesRegex(ValidationError, "month end"):
            register.record_book_depreciation(TRUCK, entry_id="dep-mid", period_end=date(2026, 6, 15),
                                              source_record_ids=("close",))
        bare = AssetRegister()
        bare.add_asset(asset_id=LAND, acquisition_date=date(2026, 1, 5),
                       placed_in_service_date=date(2026, 1, 5), depreciable=True,
                       classification_reason=None, cost="900.00", business_use_percent="100",
                       source_record_ids=("printer",))
        with self.assertRaisesRegex(ValidationError, "policy"):
            bare.record_book_depreciation(LAND, entry_id="dep-1", period_end=date(2026, 1, 31),
                                          source_record_ids=("close",))

    def test_rounding_never_drifts(self):
        register = AssetRegister()
        register.add_asset(asset_id=TRUCK, acquisition_date=date(2026, 1, 1),
                           placed_in_service_date=date(2026, 1, 1), depreciable=True,
                           classification_reason=None, cost="1000.00", business_use_percent="100",
                           source_record_ids=("laptop",))
        register.set_book_policy(TRUCK, useful_life_months=36, salvage_value="0",
                                 source_record_ids=("laptop-policy",))
        rows = register.book_schedule(TRUCK, date(2029, 2, 28))
        # 1,000/36 = 27.777...: 27.78, then 55.56 - 27.78 = 27.78, then 83.33 - 55.56 = 27.77.
        self.assertEqual([row["depreciation"] for row in rows[:3]], ["27.78", "27.78", "27.77"])
        self.assertEqual(rows[35]["accumulated"], "1000.00")
        self.assertEqual(rows[-1]["depreciation"], "0.00")

    def test_recorded_entries_tie_to_the_ledger_and_disposal_uses_book_value(self):
        register = register_with_truck()
        first = register.record_book_depreciation(TRUCK, entry_id="dep-2026-06",
                                                  period_end=date(2026, 6, 30),
                                                  source_record_ids=("close-2026-06",))
        self.assertEqual(first["amount"], "2000.00")  # March to June, 4 x 500.00
        second = register.record_book_depreciation(TRUCK, entry_id="dep-2026-12",
                                                   period_end=date(2026, 12, 31),
                                                   source_record_ids=("close-2026-12",))
        self.assertEqual(second["amount"], "3300.00")  # July to December, 6 x 550.00
        with self.assertRaisesRegex(ValidationError, "date order"):
            register.record_book_depreciation(TRUCK, entry_id="late", period_end=date(2026, 9, 30),
                                              source_record_ids=("late",))
        with self.assertRaisesRegex(ValidationError, "already recorded"):
            register.add_improvement(TRUCK, improvement_id=str(uuid4()), placed_on=date(2026, 5, 1),
                                     cost="10.00", source_record_ids=("backdated",))
        unposted = register.reconcile_book_depreciation(date(2026, 12, 31), "0")
        self.assertEqual((unposted["scheduled"], unposted["recorded"], unposted["posted"]),
                         ("5300.00", "5300.00", "0"))
        self.assertFalse(unposted["reconciled"])
        receipt = {"command_id": "c1", "generation": 1, "payload_hash": "h",
                   "native_transaction_id": "t1", "posted_on": "2026-06-30", "splits": []}
        register.record_depreciation_receipt("dep-2026-06", receipt)
        register.record_depreciation_receipt("dep-2026-12", {**receipt, "command_id": "c2",
                                                             "posted_on": "2026-12-31"})
        tied = register.reconcile_book_depreciation(date(2026, 12, 31), "5300.00")
        self.assertTrue(tied["reconciled"])
        short = register.reconcile_book_depreciation(date(2026, 12, 31), "5250.00")
        self.assertEqual(short["ledger_difference"], "-50.00")
        self.assertFalse(short["reconciled"])
        # Sold April 20, 2027. Depreciation runs through March: 3 x 550.00 = 1,650.00 more.
        with self.assertRaisesRegex(ValidationError, "month before disposal"):
            register.dispose_at_book_value(TRUCK, date(2027, 4, 20), "30000.00", ("sale",))
        third = register.record_book_depreciation(TRUCK, entry_id="dep-2027-03",
                                                  period_end=date(2027, 3, 31),
                                                  source_record_ids=("close-2027-03",))
        self.assertEqual(third["amount"], "1650.00")
        sale = register.dispose_at_book_value(TRUCK, date(2027, 4, 20), "30000.00", ("sale",))
        # 36,000 + 1,200 - (5,300 + 1,650) = 30,250.00 net book value; 30,000 - 30,250 = -250.00.
        self.assertEqual((sale["book_basis"], sale["gain_or_loss"]), ("30250.00", "-250.00"))
        self.assertEqual(register.book_schedule(TRUCK, date(2027, 12, 31))[-1]["accumulated"], "6950.00")

    def test_land_takes_no_book_policy(self):
        register = AssetRegister()
        register.add_asset(asset_id=LAND, acquisition_date=date(2026, 1, 5),
                           placed_in_service_date=date(2026, 1, 5), depreciable=False,
                           classification_reason="Land is not depreciated", cost="80000.00",
                           business_use_percent="100", source_record_ids=("deed",))
        with self.assertRaisesRegex(ValidationError, "Land is not depreciated"):
            register.set_book_policy(LAND, useful_life_months=12, salvage_value="0",
                                     source_record_ids=("bad-policy",))
        sale = register.dispose_at_book_value(LAND, date(2027, 1, 5), "95000.00", ("land-sale",))
        self.assertEqual(sale["gain_or_loss"], "15000.00")


class TaxDepreciationTests(unittest.TestCase):
    def test_table_a1_rates_add_to_100_percent(self):
        for years, rates in PUB_946_TABLE_A1["rates"].items():
            with self.subTest(years=years):
                self.assertEqual(sum(Decimal(rate) for rate in rates), Decimal("100"))
                self.assertEqual(len(rates), years + 1)

    def test_irs_office_furniture_example(self):
        # Publication 946: $10,000 of 7-year office furniture, half-year convention.
        schedule = macrs_schedule(basis="10000.00", recovery_years=7, placed_in_service_year=2025)
        self.assertEqual([row["depreciation"] for row in schedule["years"]],
                         ["1429.00", "2449.00", "1749.00", "1249.00", "893.00", "892.00",
                          "893.00", "446.00"])
        for kwargs in ({"convention": "mid_quarter"}, {"recovery_years": 39},
                       {"listed_property": True, "business_use_percent": "50"},
                       {"section_179": "10000.01"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(DepreciationError):
                macrs_schedule(**{"basis": "10000.00", "recovery_years": 7,
                                  "placed_in_service_year": 2025, **kwargs})

    def test_federal_and_state_schedules_stay_out_of_the_books(self):
        register = register_with_truck()
        register.add_tax_attribute(TRUCK, tax_year=2026, jurisdiction="US-federal", method="MACRS",
                                   basis="50000.00", recovery_years=5, convention="half_year",
                                   section_179="10000.00", bonus_percent="40",
                                   source_record_ids=("federal-elections",))
        register.add_tax_attribute(TRUCK, tax_year=2026, jurisdiction="State-example", method="MACRS",
                                   basis="50000.00", recovery_years=5, convention="half_year",
                                   source_record_ids=("state-conformity",))
        register.set_business_use(TRUCK, tax_year=2026, business_use_percent="80",
                                  source_record_ids=("mileage-log-2026",))
        federal = register.tax_depreciation_schedule(TRUCK, "US-federal")
        # 50,000 x 80% = 40,000; less 10,000 section 179 = 30,000; 40% bonus = 12,000;
        # 18,000 left at 20%, 32%, 19.2%, 11.52%, 11.52%, 5.76%.
        self.assertEqual((federal["business_basis"], federal["special_allowance"],
                          federal["depreciable_basis"], federal["first_year_total"]),
                         ("40000.00", "12000.00", "18000.00", "25600.00"))
        self.assertEqual([row["depreciation"] for row in federal["years"]],
                         ["3600.00", "5760.00", "3456.00", "2073.60", "2073.60", "1036.80"])
        state = register.tax_depreciation_schedule(TRUCK, "State-example")
        # No section 179 or bonus declared: 40,000 x 20% = 8,000 in the first year.
        self.assertEqual(state["years"][0]["depreciation"], "8000.00")
        report = register.annual_tax_depreciation(2026, "US-federal")
        self.assertEqual(report["total"], "25600.00")
        self.assertEqual(report["assets"][0]["source_record_ids"], ("federal-elections",))
        self.assertEqual(register.annual_tax_depreciation(2027, "State-example")["total"], "12800.00")
        self.assertEqual(register.book_entries, ())
        register.set_business_use(TRUCK, tax_year=2027, business_use_percent="60",
                                  source_record_ids=("mileage-log-2027",))
        with self.assertRaisesRegex(ValidationError, "recapture"):
            register.tax_depreciation_schedule(TRUCK, "US-federal")
        # The yearly report keeps going and lists the truck for review instead of failing.
        held = register.annual_tax_depreciation(2026, "US-federal")
        self.assertEqual((held["total"], held["assets"]), ("0", ()))
        self.assertEqual(held["needs_review"][0]["asset_id"], TRUCK)
        self.assertIn("recapture", held["needs_review"][0]["reason"])

    def test_disposal_takes_half_a_year(self):
        register = AssetRegister()
        register.add_asset(asset_id=TRUCK, acquisition_date=date(2026, 2, 1),
                           placed_in_service_date=date(2026, 2, 1), depreciable=True,
                           classification_reason=None, cost="10000.00", business_use_percent="100",
                           source_record_ids=("desk",))
        register.add_tax_attribute(TRUCK, tax_year=2026, jurisdiction="US-federal", method="MACRS",
                                   basis="10000.00", recovery_years=7, source_record_ids=("desk-tax",))
        register.dispose(TRUCK, date(2028, 5, 1), "5000.00", "6122.00", ("desk-sale",))
        years = register.tax_depreciation_schedule(TRUCK, "US-federal")["years"]
        # 1,429.00 and 2,449.00, then half of 1,749.00 = 874.50 in the year of sale.
        self.assertEqual([row["depreciation"] for row in years], ["1429.00", "2449.00", "874.50"])


class AssetStoreAndPostingTests(unittest.TestCase):
    def test_saved_register_replays_and_refuses_stale_or_tampered_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "assets.sqlite"
            register = register_with_truck("co")
            register.record_book_depreciation(TRUCK, entry_id="dep-2026-06", period_end=date(2026, 6, 30),
                                              source_record_ids=("close-2026-06",))
            register.add_tax_attribute(TRUCK, tax_year=2026, jurisdiction="US-federal", method="MACRS",
                                       basis="36000.00", recovery_years=5, source_record_ids=("fed",))
            store = SQLiteAssetStore(path)
            self.assertEqual(store.save(register), 1)
            reopened = SQLiteAssetStore(path).load("fleet")
            self.assertEqual(reopened.to_payload(), register.to_payload())
            self.assertEqual(reopened.book_entries[0]["amount"], "2000.00")
            self.assertEqual(reopened.tax_depreciation_schedule(TRUCK, "US-federal")["years"][0]["depreciation"],
                             "7200.00")
            stale = SQLiteAssetStore(path).load("fleet")
            reopened.record_book_depreciation(TRUCK, entry_id="dep-2026-12", period_end=date(2026, 12, 31),
                                              source_record_ids=("close-2026-12",))
            SQLiteAssetStore(path).save(reopened)
            with self.assertRaisesRegex(ValidationError, "reload"):
                SQLiteAssetStore(path).save(stale)
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("UPDATE asset_register SET digest='0'")
            with self.assertRaisesRegex(ValidationError, "integrity"):
                SQLiteAssetStore(path).load("fleet")
            # A payload whose digest matches but which isn't valid is still a clean error.
            import hashlib
            broken = "not json"
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("UPDATE asset_register SET payload=?, digest=?",
                                   (broken, hashlib.sha256(broken.encode()).hexdigest()))
            with self.assertRaisesRegex(ValidationError, "could not be read"):
                SQLiteAssetStore(path).load("fleet")
            nested = Path(folder) / "new" / "folder" / "assets.sqlite"
            SQLiteAssetStore(nested).save(register_with_truck("co"))
            self.assertTrue(nested.exists())

    def test_depreciation_posts_expense_against_accumulated_depreciation(self):
        from aera.company import CompanyService
        from aera.engine import NativeResult
        from aera.models import AccountView, BookView

        class Engine:
            def __init__(self):
                self.postings = []

            @staticmethod
            def book(metadata):
                company = metadata["company_id"]
                return BookView(company, "USD", 100, tuple(
                    AccountView(code * 32, company, "USD", 100, kind)
                    for code, kind in (("a", "ASSET"), ("b", "BANK"), ("c", "EXPENSE"))))

            def create(self, profile, _template):
                return NativeResult(b"assets-v1", self.book(asdict(profile)))

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.book(metadata))

            def post(self, payload, metadata, posting):
                self.postings.append(posting)
                return NativeResult(payload + posting.command_id.encode("ascii"),
                                    self.book(metadata), uuid4().hex)

        engine = Engine()
        service = CompanyService(engine)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Assets.aera"
            service.create(path, name="Synthetic asset company")
            company_id = service.inspect(path)[0].metadata["company_id"]
            store = SQLiteAssetStore(Path(folder) / "assets.sqlite")
            register = register_with_truck(company_id)
            register.record_book_depreciation(TRUCK, entry_id="dep-2026-12", period_end=date(2026, 12, 31),
                                              source_record_ids=("close-2026",))
            store.save(register)
            with self.assertRaisesRegex(ValueError, "expense account"):
                service.post_asset_depreciation(path, store, "fleet", "dep-2026-12",
                                                expense_account_id="a" * 32,
                                                accumulated_account_id="a" * 32,
                                                expected_generation=0, actor="reviewer", approved=True)
            with self.assertRaisesRegex(ValueError, "asset account"):
                service.post_asset_depreciation(path, store, "fleet", "dep-2026-12",
                                                expense_account_id="c" * 32,
                                                accumulated_account_id="b" * 32,
                                                expected_generation=0, actor="reviewer", approved=True)
            receipt = service.post_asset_depreciation(path, store, "fleet", "dep-2026-12",
                                                      expense_account_id="c" * 32,
                                                      accumulated_account_id="a" * 32,
                                                      expected_generation=0, actor="reviewer",
                                                      approved=True)
            splits = {(split.account_id, split.value_minor) for split in engine.postings[0].splits}
            self.assertEqual(splits, {("c" * 32, 530000), ("a" * 32, -530000)})
            again = service.post_asset_depreciation(path, store, "fleet", "dep-2026-12",
                                                    expense_account_id="c" * 32,
                                                    accumulated_account_id="a" * 32,
                                                    expected_generation=receipt.generation,
                                                    actor="reviewer", approved=True)
            self.assertEqual((again.command_id, len(engine.postings)), (receipt.command_id, 1))
            saved = store.load("fleet")
            self.assertTrue(saved.reconcile_book_depreciation(date(2026, 12, 31), "5300.00")["reconciled"])


if __name__ == "__main__":
    unittest.main()
