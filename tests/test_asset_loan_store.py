import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from aera import asset_loan_store
from aera.asset_loan_store import AssetStoreError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore


def asset_fields(**overrides):
    fields = {"description": "Synthetic machine", "acquisition_date": "2026-01-15",
              "placed_in_service": "2026-02-01", "cost": "1200.00", "salvage": "0.00",
              "useful_life_years": 3, "depreciable": True,
              "depreciable_reason": "Book depreciation under company policy", "business_use_pct": "100"}
    fields.update(overrides)
    return fields


def loan_fields(**overrides):
    fields = {"name": "Synthetic loan", "principal": "12000.00", "annual_rate": "6",
              "periods": 12, "start_date": "2026-01-01"}
    fields.update(overrides)
    return fields


class AssetRegisterTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")

    def test_asset_round_trip_with_straight_line_schedule(self):
        saved = asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        self.assertEqual(saved["cost_basis"], "1200.00")
        self.assertEqual(saved["business_basis"], "1200.00")
        self.assertEqual([row["amount"] for row in saved["schedule"]], ["400.00", "400.00", "400.00"])
        self.assertEqual(saved["schedule"][-1]["net_book_value"], "0.00")
        reopened = asset_loan_store.list_assets(CompanyStore(self.path))
        self.assertEqual(reopened[0]["description"], "Synthetic machine")
        self.assertEqual(reopened[0]["schedule"], saved["schedule"])
        asset_loan_store.remove_asset(CompanyStore(self.path), "asset-1")
        self.assertEqual(asset_loan_store.list_assets(CompanyStore(self.path)), [])

    def test_improvements_change_the_basis_and_schedule(self):
        fields = asset_fields(asset_id="asset-1", salvage="200.00", business_use_pct="80",
                              improvements=[{"improvement_id": "imp-1", "date": "2026-03-01", "amount": "600.00"}])
        saved = asset_loan_store.add_asset(self.store, fields)
        self.assertEqual(saved["cost_basis"], "1800.00")
        self.assertEqual(saved["business_basis"], "1440.00")
        self.assertEqual([row["amount"] for row in saved["schedule"]], ["533.33", "533.33", "533.34"])

    def test_non_depreciable_asset_has_no_schedule_and_needs_a_reason(self):
        saved = asset_loan_store.add_asset(self.store, asset_fields(
            asset_id="land", depreciable=False, useful_life_years=0, depreciable_reason="Land is not depreciated"))
        self.assertEqual(saved["schedule"], ())
        with self.assertRaises(AssetStoreError):
            asset_loan_store.add_asset(self.store, asset_fields(asset_id="land-2", depreciable=False,
                                                                useful_life_years=0, depreciable_reason=" "))

    def test_asset_refusals_save_nothing(self):
        cases = [
            asset_fields(asset_id="a", cost="-1.00"),
            asset_fields(asset_id="a", cost="10.001"),
            asset_fields(asset_id="a", salvage="2000.00"),
            asset_fields(asset_id="a", placed_in_service="2025-01-01"),
            asset_fields(asset_id="a", acquisition_date="not-a-date"),
            asset_fields(asset_id="a", useful_life_years=0),
            asset_fields(asset_id="a", business_use_pct="101"),
            asset_fields(asset_id="a", depreciable_reason=""),
            asset_fields(asset_id="a", improvements=[{"improvement_id": "i", "date": "2025-12-01", "amount": "5.00"}]),
        ]
        before = self.store.load_records()
        for index, fields in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(AssetStoreError):
                    asset_loan_store.add_asset(self.store, fields)
        self.assertEqual(self.store.load_records(), before)

    def test_duplicate_asset_id_is_refused(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))

    def test_remove_missing_asset_is_refused(self):
        with self.assertRaises(AssetStoreError):
            asset_loan_store.remove_asset(self.store, "missing")


class LoanRegisterTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")

    def test_loan_round_trip_with_amortization_schedule(self):
        saved = asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        self.assertEqual(saved["monthly_payment"], "1032.80")
        self.assertEqual(len(saved["schedule"]), 12)
        self.assertEqual(saved["final_balance"], "0.00")
        self.assertEqual(saved["schedule"][-1]["closing_balance"], "0.00")
        closed = Decimal(saved["schedule"][-1]["payment"]) - Decimal(saved["schedule"][-1]["interest"])
        self.assertEqual(saved["schedule"][-1]["principal"], f"{closed:.2f}")
        reopened = asset_loan_store.list_loans(CompanyStore(self.path))
        self.assertEqual(reopened[0]["schedule"], saved["schedule"])
        asset_loan_store.remove_loan(CompanyStore(self.path), "loan-1")
        self.assertEqual(asset_loan_store.list_loans(CompanyStore(self.path)), [])

    def test_loan_refusals_save_nothing(self):
        cases = [
            loan_fields(loan_id="l", principal="0.00"),
            loan_fields(loan_id="l", principal="-5.00"),
            loan_fields(loan_id="l", annual_rate="-1"),
            loan_fields(loan_id="l", annual_rate="101"),
            loan_fields(loan_id="l", periods=0),
            loan_fields(loan_id="l", periods=601),
            loan_fields(loan_id="l", periods="12"),
            loan_fields(loan_id="l", start_date="12/01/2026"),
            loan_fields(loan_id="l", name=""),
        ]
        before = self.store.load_records()
        for index, fields in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(AssetStoreError):
                    asset_loan_store.add_loan(self.store, fields)
        self.assertEqual(self.store.load_records(), before)

    def test_duplicate_loan_id_and_missing_remove_are_refused(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.remove_loan(self.store, "missing")

    def test_register_groups_round_trip_through_records_codec(self):
        asset = asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        loan = asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        from aera.company_records import load_state
        state = load_state(CompanyStore(self.path))
        text = encode_records({**state, "assets": [asset], "loans": [loan]})
        restored = decode_records(text)
        self.assertEqual(restored["assets"][0]["asset_id"], "asset-1")
        self.assertEqual(restored["loans"][0]["loan_id"], "loan-1")


if __name__ == "__main__":
    unittest.main()
