"""Book depreciation and asset disposal reach the ledger. Worked by hand in the comments."""
import unittest
from decimal import Decimal as D
from uuid import uuid4

from aera.assets import Asset
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from aera.ui.worksheet_logic import AssetDisposalSheet, BookDepreciationSheet
from tests import test_itemized_inventory as base


class Tests(base.ItemizedInventoryBase):
    def setUp(self):
        super().setUp()
        store = CompanyStore(self.path)
        self.accum = self.ws.service.create_account(
            self.path, command_id=str(uuid4()), name="Accumulated depreciation", account_type="ASSET",
            parent_id=next(a["account_id"] for a in load_state(store)["chart"]["accounts"] if a["name"] == "Assets"), code="1590", expected_generation=store.read().generation, actor="synthetic-test",
            approved=True).native_transaction_id
        services.save_asset(self.ws, Asset("VAN", "Van", "2025-01-05", "2025-01-05", D("10000.00"), True,
                                           "business van", D("100")))

    def balance(self, account):
        return sum((D(v) for p in self.postings() for a, v in p["splits"] if a == account), D(0))

    def data(self, year):
        return {"entry": [[year, f"{year}-12-31", "Office and administration", "Accumulated depreciation"]],
                "assets": [["VAN", "5", "1000"]]}

    def test_depreciation_catches_up_once_and_disposal_balances(self):
        sheet = BookDepreciationSheet(self.ws)
        # (10,000 - 1,000) / 5 = 1,800 a year; 2026 is year 2, so 3,600 is due when nothing was posted.
        self.assertEqual(sheet.compute(self.data("2026")), [("VAN", "3600.00")])
        sheet.post(self.data("2026"))
        self.assertEqual(self.balance(self.accum), D("-3600.00"))
        with self.assertRaisesRegex(ValueError, "Nothing is left"):
            sheet.post(self.data("2026"))
        services.void_posting(self.ws, self.postings()[-1]["command_id"], "2026-12-31", "Wrong account")
        self.assertEqual(sheet.compute(self.data("2026")), [("VAN", "3600.00")])
        sheet.post(self.data("2026"))
        # Sold for 7,000: book value 10,000 - 3,600 = 6,400, so a 600 gain.
        row = ["VAN", "2026-12-31", "7000", "Operating bank", "Equipment", "Accumulated depreciation",
               "Other income", ""]
        disposal = AssetDisposalSheet(self.ws)
        before = self.balance(self.ids["Operating bank"])
        disposal.dispose({"disposal": [row]})
        self.assertEqual(self.balance(self.accum), D("0"))
        self.assertEqual(self.balance(self.ids["Operating bank"]) - before, D("7000"))
        self.assertEqual(self.balance(self.ids["Other income"]), D("-600.00"))
        self.assertEqual(self.balance(self.ids["Equipment"]), D("-10000.00"))
        with self.assertRaisesRegex(ValueError, "already disposed"):
            disposal.dispose({"disposal": [row]})
        self.assertEqual(sheet.compute(self.data("2027")), [])

        def exported(year):
            return services.build_taxora_export(self.ws, year, "accrual")["assets"]
        self.assertNotIn("disposition", exported(2025)[0])  # still owned then
        sold = exported(2026)[0]["disposition"]
        self.assertEqual((sold["date"], sold["proceeds"], sold["book_depreciation"], sold["book_gain_or_loss"]),
                         ("2026-12-31", "7000.00", "3600.00", "600.00"))
        self.assertEqual(exported(2027), [])


if __name__ == "__main__":
    unittest.main()
