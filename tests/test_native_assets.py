"""Native GnuCash test for asset depreciation and disposal posting. Synthetic company only."""
from decimal import Decimal
import os
from pathlib import Path
import tempfile
import unittest
from uuid import NAMESPACE_URL, uuid5

from aera import asset_loan_store, chart_records
from aera.company import CompanyService
from aera.engine import GnuCashEngine
from aera.postings import read_postings
from aera.storage import CompanyStore


@unittest.skipUnless(os.environ.get("AERA_RUN_NATIVE") == "1",
    "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class NativeAssetTests(unittest.TestCase):
    def setUp(self):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(prefix="native-assets-", dir=runtime)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), self.folder / "stage")
        self.service = CompanyService(self.engine)
        self.path = self.folder / "Native assets.aera"
        self.service.create(self.path, name="Native asset synthetic company")
        self.store = CompanyStore(self.path)
        chart = chart_records.read_chart(self.store)
        self.assets_parent = next(a["account_id"] for a in chart["accounts"] if a["name"] == "Assets")
        self.expenses_parent = next(a["account_id"] for a in chart["accounts"] if a["name"] == "Expenses")
        self.equipment = next(a["account_id"] for a in chart["accounts"] if a["name"] == "Equipment")
        self.other_income = next(a["account_id"] for a in chart["accounts"] if a["name"] == "Other income")
        self.bank = next(a["account_id"] for a in chart["accounts"] if a["name"] == "Operating bank")
        self.accumulated = self.service.create_account(
            self.path, command_id=str(uuid5(NAMESPACE_URL, "native-asset-accum")),
            name="Accumulated depreciation synthetic", account_type="ASSET", parent_id=self.assets_parent,
            code="1091", expected_generation=0, actor="synthetic-test", approved=True).native_transaction_id
        self.expense = self.service.create_account(
            self.path, command_id=str(uuid5(NAMESPACE_URL, "native-asset-expense")),
            name="Depreciation expense synthetic", account_type="EXPENSE", parent_id=self.expenses_parent,
            code="5901", expected_generation=1, actor="synthetic-test", approved=True).native_transaction_id

    def test_depreciation_and_gain_disposal_post_and_read_back(self):
        saved = asset_loan_store.add_asset(self.store, {
            "asset_id": "asset-1", "description": "Native machine synthetic",
            "acquisition_date": "2026-01-15", "placed_in_service": "2026-02-01", "cost": "1200.00",
            "salvage": "0.00", "useful_life_years": 3, "depreciable": True,
            "depreciable_reason": "Synthetic book policy", "business_use_pct": "100",
            "asset_account_id": self.equipment, "accumulated_account_id": self.accumulated,
            "expense_account_id": self.expense,
            "disposal_proceeds_account_id": self.bank,
            "disposal_gain_loss_account_id": self.other_income})
        self.assertEqual(saved["schedule"][0]["amount"], "400.00")
        depreciation = asset_loan_store.post_depreciation(self.store, "asset-1", 1, service=self.service)
        self.assertEqual((depreciation["posted"], depreciation["total"]), (1, Decimal("400.00")))
        again = asset_loan_store.post_depreciation(self.store, "asset-1", 1, service=self.service)
        self.assertEqual((again["posted"], again["already_posted"]), (0, 1))
        asset_loan_store.dispose_asset_record(self.store, "asset-1", "2027-06-15", "900.00", "Sold")
        disposal = asset_loan_store.post_disposal(self.store, "asset-1", service=self.service)
        self.assertEqual((disposal["posted"], disposal["gain_loss"]), (1, Decimal("100.00")))
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 2)
        self.assertEqual(postings[0]["posted_on"], "2027-01-31")
        self.assertEqual(postings[0]["splits"], [[self.expense, "400.00"], [self.accumulated, "-400.00"]])
        self.assertEqual(postings[1]["posted_on"], "2027-06-15")
        self.assertEqual(postings[1]["splits"],
                         [[self.bank, "900.00"], [self.accumulated, "400.00"],
                          [self.equipment, "-1200.00"], [self.other_income, "-100.00"]])
        self.assertEqual(sum(Decimal(value) for _account, value in postings[1]["splits"]), Decimal("0.00"))
        retry = asset_loan_store.post_disposal(self.store, "asset-1", service=self.service)
        self.assertEqual((retry["posted"], retry["already_posted"]), (0, 1))
        self.assertEqual(len(read_postings(self.store)), 2)
        self.assertTrue(asset_loan_store.list_assets(self.store)[0]["disposal_posted"])


if __name__ == "__main__":
    unittest.main()
