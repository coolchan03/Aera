"""Edit saved assets and loans, and record an asset disposal (records only). Synthetic data."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import asset_loan_store
from aera.asset_loan_store import AssetStoreError
from aera.company_records import load_state, update_group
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


def _mark(store, group, key, record_id, field, value):
    def mutate(items):
        out = []
        for item in items:
            if isinstance(item, dict) and item.get(key) == record_id:
                item = dict(item)
                item[field] = value
            out.append(item)
        return out, None
    update_group(store, group, list, mutate)


class DisposalSummaryTests(unittest.TestCase):
    def test_gain_loss_and_no_gain_cases(self):
        asset = {"cost": "1200.00", "salvage": "0.00", "useful_life_years": 3, "depreciable": True,
                 "placed_in_service": "2026-02-01", "improvements": []}
        # One full 12-month depreciation year ends 2027-01-31 (accumulated 400.00).
        gain = asset_loan_store.disposal_summary({**asset, "disposed": True, "disposal_date": "2027-06-15",
                                                  "disposal_proceeds": "900.00"})
        self.assertEqual((gain["disposed"], gain["kind"], gain["accumulated"], gain["net_book_value"],
                          gain["gain_loss"], gain["proceeds"]),
                         (True, "gain", D("400.00"), D("800.00"), D("100.00"), D("900.00")))
        loss = asset_loan_store.disposal_summary({**asset, "disposed": True, "disposal_date": "2027-06-15",
                                                  "disposal_proceeds": "500.00"})
        self.assertEqual((loss["kind"], loss["gain_loss"]), ("loss", D("-300.00")))
        even = asset_loan_store.disposal_summary({**asset, "disposed": True, "disposal_date": "2027-06-15",
                                                  "disposal_proceeds": "800.00"})
        self.assertEqual((even["kind"], even["gain_loss"]), ("none", D("0.00")))
        # Before the first year end no depreciation is taken (no partial-year depreciation).
        early = asset_loan_store.disposal_summary({**asset, "disposed": True, "disposal_date": "2026-06-01",
                                                   "disposal_proceeds": "1200.00"})
        self.assertEqual((early["accumulated"], early["net_book_value"], early["gain_loss"]),
                         (D("0.00"), D("1200.00"), D("0.00")))
        # Improvements are part of the cost basis: 1800 / 3 = 600 per year.
        improved = asset_loan_store.disposal_summary({**asset, "disposed": True, "disposal_date": "2028-06-15",
                                                      "disposal_proceeds": "700.00",
                                                      "improvements": [{"improvement_id": "imp-1",
                                                                        "date": "2026-03-01",
                                                                        "amount": "600.00"}]})
        self.assertEqual((improved["accumulated"], improved["net_book_value"], improved["gain_loss"]),
                         (D("1200.00"), D("600.00"), D("100.00")))

    def test_non_depreciable_asset_and_not_disposed(self):
        land = {"cost": "1200.00", "salvage": "0.00", "useful_life_years": 0, "depreciable": False,
                "placed_in_service": "2026-02-01", "improvements": [],
                "disposed": True, "disposal_date": "2026-06-01", "disposal_proceeds": "1500.00"}
        result = asset_loan_store.disposal_summary(land)
        self.assertEqual((result["accumulated"], result["gain_loss"], result["kind"]),
                         (D("0.00"), D("300.00"), "gain"))
        open_asset = asset_loan_store.disposal_summary({"disposed": False})
        self.assertEqual((open_asset["disposed"], open_asset["kind"], open_asset["gain_loss"]),
                         (False, "none", D("0.00")))

    def test_salvage_is_respected_in_the_schedule(self):
        asset = {"cost": "1200.00", "salvage": "200.00", "useful_life_years": 2, "depreciable": True,
                 "placed_in_service": "2026-02-01", "improvements": [],
                 "disposed": True, "disposal_date": "2028-06-15", "disposal_proceeds": "0.00"}
        result = asset_loan_store.disposal_summary(asset)
        self.assertEqual((result["accumulated"], result["net_book_value"], result["gain_loss"]),
                         (D("1000.00"), D("200.00"), D("-200.00")))


class AssetDisposalRecordTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")

    def test_dispose_records_and_lists_summary(self):
        saved = asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        self.assertEqual((saved["disposed"], saved["disposal_date"], saved["disposal_proceeds"]), (False, "", "0.00"))
        self.assertEqual(saved["disposal"]["kind"], "none")
        summary = asset_loan_store.dispose_asset_record(self.store, "asset-1", "2027-06-15", "900.00", "Sold")
        self.assertEqual((summary["disposed"], summary["kind"], summary["accumulated"], summary["gain_loss"]),
                         (True, "gain", D("400.00"), D("100.00")))
        loaded = asset_loan_store.list_assets(self.store)[0]
        self.assertEqual((loaded["disposed"], loaded["disposal_date"], loaded["disposal_proceeds"],
                          loaded["disposal_note"]), (True, "2027-06-15", "900.00", "Sold"))
        self.assertEqual(loaded["disposal"], {"disposed": True, "disposal_date": "2027-06-15",
                                              "proceeds": "900.00", "accumulated": "400.00",
                                              "net_book_value": "800.00", "gain_loss": "100.00", "kind": "gain"})
        # The schedule is kept for reference; the asset is just marked disposed.
        self.assertEqual(len(loaded["schedule"]), 3)

    def test_disposal_refusals_save_nothing(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        before = self.store.load_records()
        cases = [
            ("asset-1", "2026-01-01", "100.00", "before placed in service"),
            ("asset-1", "2027-06-15", "-1.00", "negative proceeds"),
            ("asset-1", "2027-06-15", "10.001", "three decimals"),
            ("asset-1", "bad-date", "100.00", "bad date"),
            ("asset-1", "2027-06-15", "100.00", "note too long" + "x" * 300),
            ("missing", "2027-06-15", "100.00", "unknown asset"),
        ]
        for asset_id, day, proceeds, label in cases[:5]:
            with self.subTest(case=label):
                with self.assertRaises(AssetStoreError):
                    asset_loan_store.dispose_asset_record(self.store, asset_id, day, proceeds,
                                                          "x" * 301 if "too long" in label else "")
        with self.assertRaises(AssetStoreError):
            asset_loan_store.dispose_asset_record(self.store, "missing", "2027-06-15", "100.00")
        self.assertEqual(self.store.load_records(), before)
        asset_loan_store.dispose_asset_record(self.store, "asset-1", "2027-06-15", "900.00")
        after = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.dispose_asset_record(self.store, "asset-1", "2027-06-15", "900.00")
        self.assertIn("already disposed", str(ctx.exception))
        self.assertEqual(self.store.load_records(), after)

    def test_disposed_asset_refuses_depreciation_and_edit(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1", asset_account_id="acct-a",
                                                            accumulated_account_id="acct-b",
                                                            expense_account_id="acct-c"))
        asset_loan_store.dispose_asset_record(self.store, "asset-1", "2027-06-15", "900.00")
        before = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_depreciation(self.store, "asset-1", 1, service=object())
        self.assertIn("disposed", str(ctx.exception))
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.update_asset(self.store, "asset-1", {"description": "Changed"})
        self.assertIn("disposed", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)

    def test_update_asset_changes_inputs_and_keeps_id(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        updated = asset_loan_store.update_asset(self.store, "asset-1", {
            "description": "Edited machine", "cost": "1500.00", "business_use_pct": "80",
            "asset_account_id": "acct-a"})
        self.assertEqual((updated["asset_id"], updated["description"], updated["cost_basis"],
                          updated["business_basis"], updated["asset_account_id"]),
                         ("asset-1", "Edited machine", "1500.00", "1200.00", "acct-a"))
        self.assertEqual([row["amount"] for row in updated["schedule"]], ["500.00", "500.00", "500.00"])
        self.assertEqual(updated["posted_years"], [])
        # partial edit leaves other fields alone and keeps posted markers
        updated = asset_loan_store.update_asset(self.store, "asset-1", {"salvage": "300.00"})
        self.assertEqual((updated["cost_basis"], updated["salvage"], updated["description"]),
                         ("1500.00", "300.00", "Edited machine"))
        self.assertEqual(asset_loan_store.list_assets(self.store)[0]["description"], "Edited machine")

    def test_update_asset_refusals_save_nothing(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        before = self.store.load_records()
        for fields in ({"cost": "-5.00"}, {"salvage": "9999.00"}, {"unknown_field": 1},
                       {"disposed": True}, {"useful_life_years": 0}, {"cost": "10.001"}):
            with self.subTest(fields=fields):
                with self.assertRaises(AssetStoreError):
                    asset_loan_store.update_asset(self.store, "asset-1", fields)
                self.assertEqual(self.store.load_records(), before)
        with self.assertRaises(AssetStoreError):
            asset_loan_store.update_asset(self.store, "missing", {"description": "x"})
        self.assertEqual(self.store.load_records(), before)
        _mark(self.store, "assets", "asset_id", "asset-1", "posted_years", [1])
        posted = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.update_asset(self.store, "asset-1", {"description": "Changed"})
        self.assertIn("posted depreciation", str(ctx.exception))
        self.assertEqual(self.store.load_records(), posted)

    def test_update_loan_changes_inputs_and_keeps_id(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        updated = asset_loan_store.update_loan(self.store, "loan-1", {
            "name": "Edited loan", "principal": "6000.00", "periods": 6, "start_date": "2026-02-01",
            "loan_account_id": "acct-l"})
        self.assertEqual((updated["loan_id"], updated["name"], updated["principal"], updated["periods"],
                          updated["start_date"], updated["loan_account_id"]),
                         ("loan-1", "Edited loan", "6000.00", 6, "2026-02-01", "acct-l"))
        self.assertEqual(len(updated["schedule"]), 6)
        self.assertEqual(updated["posted_periods"], [])
        self.assertEqual(asset_loan_store.list_loans(self.store)[0]["name"], "Edited loan")

    def test_update_loan_refusals_save_nothing(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        before = self.store.load_records()
        for fields in ({"principal": "0.00"}, {"annual_rate": "-1"}, {"periods": 601},
                       {"start_date": "01/01/2026"}, {"unknown_field": 1}, {"periods": "12"}):
            with self.subTest(fields=fields):
                with self.assertRaises(AssetStoreError):
                    asset_loan_store.update_loan(self.store, "loan-1", fields)
                self.assertEqual(self.store.load_records(), before)
        with self.assertRaises(AssetStoreError):
            asset_loan_store.update_loan(self.store, "missing", {"name": "x"})
        self.assertEqual(self.store.load_records(), before)
        _mark(self.store, "loans", "loan_id", "loan-1", "posted_periods", [1])
        posted = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.update_loan(self.store, "loan-1", {"name": "Changed"})
        self.assertIn("posted payments", str(ctx.exception))
        self.assertEqual(self.store.load_records(), posted)

    def test_old_saved_records_load_and_dispose_and_round_trip(self):
        old_asset = {"asset_id": "old-1", "description": "Old machine", "acquisition_date": "2026-01-15",
                     "placed_in_service": "2026-02-01", "cost": "1200.00", "salvage": "0.00",
                     "useful_life_years": 3, "depreciable": True, "depreciable_reason": "Policy",
                     "business_use_pct": "100", "improvements": []}
        old_loan = {"loan_id": "old-loan", "name": "Old loan", "principal": "100.00", "annual_rate": "0",
                    "periods": 2, "start_date": "2026-01-01"}
        update_group(self.store, "assets", list, lambda _old: ([old_asset], None))
        update_group(self.store, "loans", list, lambda _old: ([old_loan], None))
        loaded = asset_loan_store.list_assets(self.store)[0]
        self.assertEqual((loaded["disposed"], loaded["disposal_date"], loaded["disposal_proceeds"],
                          loaded["disposal_note"], loaded["disposal"]["kind"]),
                         (False, "", "0.00", "", "none"))
        summary = asset_loan_store.dispose_asset_record(self.store, "old-1", "2027-06-15", "1000.00")
        self.assertEqual((summary["accumulated"], summary["kind"], summary["gain_loss"]),
                         (D("400.00"), "gain", D("200.00")))
        updated = asset_loan_store.update_loan(self.store, "old-loan", {"name": "Old loan edited"})
        self.assertEqual((updated["name"], updated["loan_account_id"], updated["posted_periods"]),
                         ("Old loan edited", "", []))
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["assets"], state["assets"])
        self.assertEqual(decode_records(text)["loans"], state["loans"])
        self.assertEqual(encode_records(decode_records(text)), text)

    def test_damaged_disposal_fields_are_refused(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        bad = load_state(self.store)
        bad["assets"][0]["disposed"] = "yes"
        self.store.save_records(encode_records(bad))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.list_assets(self.store)
        bad = load_state(self.store)
        bad["assets"][0]["disposed"] = False
        bad["assets"][0]["disposal_date"] = "2027-06-15"
        self.store.save_records(encode_records(bad))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.list_assets(self.store)
        bad = load_state(self.store)
        bad["assets"][0]["disposed"] = True
        bad["assets"][0]["disposal_date"] = ""
        self.store.save_records(encode_records(bad))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.list_assets(self.store)


if __name__ == "__main__":
    unittest.main()
