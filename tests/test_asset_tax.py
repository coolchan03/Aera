import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import asset_loan_store, asset_tax
from aera.asset_tax import AssetTaxError
from aera.company_records import load_state, update_group
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.tax_rules import MISSING


def asset_fields(**overrides):
    fields = {"description": "Synthetic machine", "acquisition_date": "2026-01-15",
              "placed_in_service": "2026-02-01", "cost": "1200.00", "salvage": "0.00",
              "useful_life_years": 3, "depreciable": True,
              "depreciable_reason": "Book depreciation under company policy", "business_use_pct": "100"}
    fields.update(overrides)
    return fields


class AssetTaxTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic native bytes")
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))

    def test_save_list_missing_and_report_source_evidence(self):
        first = asset_tax.save_line(self.store, {
            "asset_id": "asset-1", "year": 2026, "jurisdiction": "ZZ",
            "method": "straight-line", "rate": "20", "amount": "240.00",
            "source": "Synthetic tax schedule row 1"})
        second = asset_tax.save_line(self.store, {
            "asset_id": "asset-1", "year": 2026, "jurisdiction": "ZZ",
            "method": MISSING, "rate": MISSING, "amount": MISSING,
            "source": "Synthetic tax schedule row 2 (not sourced)"})
        self.assertEqual(first["amount"], D("240.00"))
        self.assertIs(second["amount"], MISSING)
        self.assertIs(second["method"], MISSING)
        self.assertEqual(len(asset_tax.list_lines(self.store, 2026, "ZZ")), 2)
        report = asset_tax.annual_report(self.store, 2026, "ZZ")
        self.assertEqual(report["total"], D("240.00"))
        self.assertEqual(report["missing"], ("asset-1",))
        self.assertEqual(report["missing_fields"][0]["fields"], ("amount", "rate", "method"))
        csv_text = asset_tax.annual_csv(self.store, 2026, "ZZ")
        self.assertIn("Synthetic tax schedule row 1", csv_text)
        self.assertIn("MISSING", csv_text)
        self.assertIn("asset-1", csv_text)

    def test_refusals_save_nothing_and_damaged_data_is_refused(self):
        asset_tax.save_line(self.store, {"asset_id": "asset-1", "year": 2026, "jurisdiction": "ZZ",
                                         "method": "straight-line", "rate": "20",
                                         "amount": "10.00", "source": "Synthetic"})
        before = self.store.load_records()
        with self.assertRaises(AssetTaxError):
            asset_tax.save_line(self.store, {"asset_id": "asset-1", "year": 2026, "jurisdiction": "ZZ",
                                             "method": "straight-line", "rate": "20",
                                             "amount": "10.00", "source": "Duplicate"})
        with self.assertRaises(AssetTaxError):
            asset_tax.save_line(self.store, {"asset_id": "missing", "year": 2026, "jurisdiction": "ZZ",
                                             "method": "x", "rate": "1", "amount": "1", "source": "s"})
        with self.assertRaises(AssetTaxError):
            asset_tax.save_line(self.store, {"asset_id": "asset-1", "year": 2026, "jurisdiction": "ZZ",
                                             "method": "other", "rate": "1", "amount": "1", "source": " "})
        with self.assertRaises(AssetTaxError):
            asset_tax.save_line(self.store, {"asset_id": "asset-1", "year": 2026, "jurisdiction": "ZZ",
                                             "method": "other", "rate": "1", "amount": "1",
                                             "source": "s", "extra": 1})
        self.assertEqual(self.store.load_records(), before)
        state = load_state(self.store)
        state["asset_tax"]["lines"][0]["amount"] = "bad"
        self.store.save_records(encode_records(state))
        with self.assertRaises(AssetTaxError):
            asset_tax.list_lines(self.store)
        state = load_state(self.store)
        state["asset_tax"]["lines"][0]["amount"] = "10.00"
        self.store.save_records(encode_records(state))
        self.assertEqual(decode_records(encode_records(state))["asset_tax"], state["asset_tax"])
        removed = asset_tax.remove_line(self.store, asset_tax.list_lines(self.store)[0]["line_id"])
        self.assertEqual(removed["asset_id"], "asset-1")
        self.assertEqual(asset_tax.list_lines(self.store), [])

    def test_empty_year_report_is_zero_not_a_claim(self):
        report = asset_tax.annual_report(self.store, 2027)
        self.assertEqual((report["total"], report["lines"], report["missing"]), (D("0"), (), ()))


if __name__ == "__main__":
    unittest.main()
