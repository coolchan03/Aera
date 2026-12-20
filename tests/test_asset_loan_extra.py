"""Asset disposal posting and loan extra principal/fees/escrow/assumption history. Synthetic only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import asset_loan_store
from aera.asset_loan_store import AssetStoreError
from aera.company import CompanyService
from aera.models import AccountView, BookView
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
LIABILITY = "c" * 32
EXPENSE = "d" * 32
ASSET = "e" * 32
ACCUM = "f" * 32
ESCROW = "9" * 32


class StoreEngine(DemoEngine):
    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView(BANK, identity, "USD", 100, "BANK"),
            AccountView(INCOME, identity, "USD", 100, "INCOME"),
            AccountView(LIABILITY, identity, "USD", 100, "LIABILITY"),
            AccountView(EXPENSE, identity, "USD", 100, "EXPENSE"),
            AccountView(ASSET, identity, "USD", 100, "ASSET"),
            AccountView(ACCUM, identity, "USD", 100, "ASSET"),
            AccountView(ESCROW, identity, "USD", 100, "ASSET"),
        ))


def asset_fields(**overrides):
    fields = {"description": "Synthetic machine", "acquisition_date": "2026-01-15",
              "placed_in_service": "2026-02-01", "cost": "1200.00", "salvage": "0.00",
              "useful_life_years": 3, "depreciable": True,
              "depreciable_reason": "Book depreciation under company policy", "business_use_pct": "100",
              "asset_account_id": ASSET, "accumulated_account_id": ACCUM, "expense_account_id": EXPENSE,
              "disposal_proceeds_account_id": BANK, "disposal_gain_loss_account_id": INCOME}
    fields.update(overrides)
    return fields


def loan_fields(**overrides):
    fields = {"name": "Synthetic loan", "principal": "1000.00", "annual_rate": "0",
              "periods": 2, "start_date": "2026-01-01", "loan_account_id": LIABILITY,
              "interest_account_id": EXPENSE, "payment_account_id": BANK}
    fields.update(overrides)
    return fields


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(StoreEngine())
        self.service.create(self.path, name="Synthetic Assets Loans")
        self.store = CompanyStore(self.path)


class AssetExtrasTests(StoreCase):
    def test_gain_disposal_posts_balanced_journal_and_retry_is_idempotent(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        asset_loan_store.dispose_asset_record(self.store, "asset-1", "2027-06-15", "900.00", "Sold")
        result = asset_loan_store.post_disposal(self.store, "asset-1", service=self.service)
        self.assertEqual((result["posted"], result["already_posted"], result["gain_loss"]),
                         (1, 0, D("100.00")))
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        posting = postings[0]
        self.assertEqual(posting["posted_on"], "2027-06-15")
        self.assertEqual(posting["splits"],
                         [[BANK, "900.00"], [ACCUM, "400.00"], [ASSET, "-1200.00"], [INCOME, "-100.00"]])
        self.assertEqual(sum(D(v) for _, v in posting["splits"]), D("0.00"))
        self.assertTrue(asset_loan_store.list_assets(self.store)[0]["disposal_posted"])
        again = asset_loan_store.post_disposal(self.store, "asset-1", service=self.service)
        self.assertEqual((again["posted"], again["already_posted"]), (0, 1))
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_loss_disposal_without_accumulated_account_posts_loss_debit(self):
        asset_loan_store.add_asset(self.store, asset_fields(
            asset_id="loss", accumulated_account_id="",
            disposal_proceeds_account_id=BANK, disposal_gain_loss_account_id=EXPENSE))
        asset_loan_store.dispose_asset_record(self.store, "loss", "2026-06-01", "100.00")
        result = asset_loan_store.post_disposal(self.store, "loss", service=self.service)
        self.assertEqual(result["gain_loss"], D("-1100.00"))
        posting = read_postings(self.store)[0]
        self.assertEqual(posting["splits"],
                         [[BANK, "100.00"], [ASSET, "-1200.00"], [EXPENSE, "1100.00"]])

    def test_disposal_refusals_save_and_post_nothing(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="plain", disposal_proceeds_account_id="",
                                                            disposal_gain_loss_account_id=""))
        before = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_disposal(self.store, "plain", service=self.service)
        self.assertIn("Record the asset disposal", str(ctx.exception))
        asset_loan_store.dispose_asset_record(self.store, "plain", "2027-06-15", "900.00")
        after_disposal = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_disposal(self.store, "plain", service=self.service)
        self.assertIn("disposal proceeds account", str(ctx.exception))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.post_disposal(self.store, "plain", service=None)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(self.store.load_records(), after_disposal)
        self.assertNotEqual(before, after_disposal)

    def test_business_use_is_explicit_without_changing_book_schedule_or_posting(self):
        asset = asset_loan_store.add_asset(self.store, asset_fields(
            asset_id="mixed", cost="1000.00", useful_life_years=2, business_use_pct="60"))
        self.assertEqual(asset["business_basis"], "600.00")
        self.assertEqual(asset["business_depreciation_total"], "600.00")
        self.assertEqual([row["business_amount"] for row in asset["schedule"]], ["300.00", "300.00"])
        self.assertIn("book depreciation posts in full", asset["schedule_basis"])
        self.assertIn("same start date", asset["schedule_basis"])
        result = asset_loan_store.post_depreciation(self.store, "mixed", 1, service=self.service)
        self.assertEqual(result["total"], D("500.00"))
        self.assertEqual(read_postings(self.store)[0]["splits"],
                         [[EXPENSE, "500.00"], [ACCUM, "-500.00"]])


class LoanExtrasTests(StoreCase):
    def test_extra_principal_and_fees_escrow_post_balanced_journals(self):
        asset_loan_store.add_loan(self.store, loan_fields(
            loan_id="loan-1", principal="1000.00", periods=2, extra_principal="200.00",
            extra_principal_period=1, fees_period="10.00", escrow_period="50.00",
            fee_account_id=EXPENSE, escrow_account_id=ESCROW))
        loan = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual([row["extra_principal"] for row in loan["schedule"]], ["200.00", "0.00"])
        self.assertEqual([row["closing_balance"] for row in loan["schedule"]], ["300.00", "0.00"])
        result = asset_loan_store.post_loan_payments(self.store, "loan-1", 1, service=self.service)
        self.assertEqual(result["total"], D("760.00"))  # 500 scheduled + 200 extra + 10 fee + 50 escrow
        posting = read_postings(self.store)[0]
        self.assertEqual(posting["splits"],
                         [[LIABILITY, "700.00"], [EXPENSE, "10.00"], [ESCROW, "50.00"], [BANK, "-760.00"]])
        self.assertEqual(sum(D(v) for _, v in posting["splits"]), D("0.00"))

    def test_extra_principal_needs_valid_period_and_fee_accounts(self):
        with self.assertRaises(AssetStoreError):
            asset_loan_store.add_loan(self.store, loan_fields(loan_id="bad", extra_principal="50.00"))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.add_loan(self.store, loan_fields(loan_id="bad", extra_principal="50.00",
                                                              extra_principal_period=3))
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="fees", fees_period="10.00"))
        before = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_loan_payments(self.store, "fees", 1, service=self.service)
        self.assertIn("fee expense account", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])

    def test_assumption_history_is_append_only_and_survives_posting(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        asset_loan_store.post_loan_payments(self.store, "loan-1", 1, service=self.service)
        updated = asset_loan_store.record_loan_assumption(
            self.store, "loan-1", "2026-03-01", "7.5", "Lender notice 2026-02")
        self.assertEqual(updated["assumption_history"][0]["annual_rate"], "7.5")
        updated = asset_loan_store.record_loan_assumption(
            self.store, "loan-1", "2026-06-01", "8", "Lender notice 2026-05")
        self.assertEqual([e["effective_on"] for e in updated["assumption_history"]],
                         ["2026-03-01", "2026-06-01"])
        before = self.store.load_records()
        for args in (("2026-06-01", "9", "Not strictly later"), ("2026-09-01", "9", "")):
            with self.assertRaises(AssetStoreError):
                asset_loan_store.record_loan_assumption(self.store, "loan-1", *args)
        self.assertEqual(self.store.load_records(), before)
        reopened = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual(len(reopened["assumption_history"]), 2)
        self.assertEqual(reopened["posted_periods"], [1])

    def test_old_saved_loan_loads_with_default_extra_fields(self):
        from aera.company_records import update_group
        old = {"loan_id": "old-1", "name": "Old loan", "principal": "100.00", "annual_rate": "0",
               "periods": 2, "start_date": "2026-01-01"}
        update_group(self.store, "loans", list, lambda _old: ([old], None))
        loaded = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual((loaded["extra_principal"], loaded["extra_principal_period"],
                          loaded["fees_period"], loaded["escrow_period"], loaded["assumption_history"]),
                         ("0.00", 0, "0.00", "0.00", []))


if __name__ == "__main__":
    unittest.main()
