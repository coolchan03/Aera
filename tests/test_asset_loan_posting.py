"""Opt-in ledger posting for fixed assets and loans. Synthetic fixtures only: a demo engine
subclass with extra synthetic accounts stands in for the native engine."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import asset_loan_store
from aera.asset_loan_store import AssetStoreError
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.models import AccountView, BookView
from aera.postings import read_postings
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
LIABILITY = "c" * 32
EXPENSE = "d" * 32
ASSET = "e" * 32
ACCUM = "f" * 32


class PostingEngine(DemoEngine):
    """Test double with synthetic bank, income, liability, expense and asset accounts."""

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
        ))


def asset_fields(**overrides):
    fields = {"description": "Synthetic machine", "acquisition_date": "2026-01-15",
              "placed_in_service": "2026-02-01", "cost": "1200.00", "salvage": "0.00",
              "useful_life_years": 3, "depreciable": True,
              "depreciable_reason": "Book depreciation under company policy", "business_use_pct": "100",
              "asset_account_id": ASSET, "accumulated_account_id": ACCUM, "expense_account_id": EXPENSE}
    fields.update(overrides)
    return fields


def loan_fields(**overrides):
    fields = {"name": "Synthetic loan", "principal": "12000.00", "annual_rate": "6",
              "periods": 12, "start_date": "2026-01-01", "loan_account_id": LIABILITY,
              "interest_account_id": EXPENSE, "payment_account_id": BANK}
    fields.update(overrides)
    return fields


class PostingCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(PostingEngine())
        self.service.create(self.path, name="Synthetic Assets and Loans")
        self.store = CompanyStore(self.path)


class DepreciationPostingTests(PostingCase):
    def test_depreciation_posts_balanced_journals_with_year_end_dates(self):
        asset = asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        result = asset_loan_store.post_depreciation(self.store, asset["asset_id"], 2, service=self.service)
        self.assertEqual((result["posted"], result["already_posted"], result["total"]),
                         (2, 0, D("800.00")))
        self.assertEqual(len(result["command_ids"]), 2)
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 2)
        self.assertEqual(postings[0]["splits"], [[EXPENSE, "400.00"], [ACCUM, "-400.00"]])
        self.assertEqual(postings[0]["posted_on"], "2027-01-31")
        self.assertEqual(postings[1]["posted_on"], "2028-01-31")
        self.assertIn("Depreciation: Synthetic machine year 1 of 3", postings[0]["description"])
        saved = asset_loan_store.list_assets(self.store)[0]
        self.assertEqual(saved["posted_years"], [1, 2])
        self.assertEqual(asset_loan_store.list_assets(self.store)[0]["asset_id"], "asset-1")

    def test_repeat_is_idempotent_and_later_year_posts_only_new_rows(self):
        asset = asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        asset_loan_store.post_depreciation(self.store, "asset-1", 2, service=self.service)
        again = asset_loan_store.post_depreciation(self.store, "asset-1", 2, service=self.service)
        self.assertEqual((again["posted"], again["already_posted"], again["total"]), (0, 2, D("0.00")))
        self.assertEqual(again["command_ids"], [])
        self.assertEqual(len(read_postings(self.store)), 2)
        later = asset_loan_store.post_depreciation(self.store, "asset-1", 3, service=self.service)
        self.assertEqual((later["posted"], later["already_posted"], later["total"]), (1, 2, D("400.00")))
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 3)
        self.assertEqual(postings[2]["posted_on"], "2029-01-31")
        self.assertEqual(asset_loan_store.list_assets(self.store)[0]["posted_years"], [1, 2, 3])

    def test_leap_day_placed_in_service_year_end(self):
        asset = asset_loan_store.add_asset(self.store, asset_fields(
            asset_id="leap", acquisition_date="2028-02-29", placed_in_service="2028-02-29",
            useful_life_years=1))
        asset_loan_store.post_depreciation(self.store, asset["asset_id"], 1, service=self.service)
        self.assertEqual(read_postings(self.store)[0]["posted_on"], "2029-02-28")

    def test_refusals_save_nothing_and_post_nothing(self):
        plain = asset_loan_store.add_asset(self.store, asset_fields(asset_id="plain", asset_account_id=""))
        land = asset_loan_store.add_asset(self.store, asset_fields(
            asset_id="land", depreciable=False, useful_life_years=0, depreciable_reason="Land is not depreciated"))
        before = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_depreciation(self.store, "plain", 1, service=self.service)
        self.assertIn("asset cost account", str(ctx.exception))
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_depreciation(self.store, "plain", 1, service=None)
        self.assertIn("No ledger engine is available", str(ctx.exception))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.post_depreciation(self.store, "land", 1, service=self.service)
        with self.assertRaises(AssetStoreError):
            asset_loan_store.post_depreciation(self.store, "missing", 1, service=self.service)
        for bad in (0, 4, "1", True):
            with self.assertRaises(AssetStoreError):
                asset_loan_store.post_depreciation(self.store, "plain", bad, service=self.service)
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(plain["posted_years"], [])

    def test_removal_refused_after_posting_and_before_allowed(self):
        asset = asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        asset_loan_store.post_depreciation(self.store, "asset-1", 1, service=self.service)
        generation = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.remove_asset(self.store, "asset-1")
        self.assertIn("posted depreciation", str(ctx.exception))
        self.assertEqual(self.store.load_records(), generation)
        other = asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-2"))
        self.assertEqual(asset_loan_store.remove_asset(self.store, other["asset_id"])["asset_id"], "asset-2")

    def test_posting_failure_keeps_earlier_rows(self):
        class FailingOnSecond:
            def __init__(self, inner):
                self.inner = inner
                self.calls = 0

            def post(self, path, command, **kwargs):
                self.calls += 1
                if self.calls == 2:
                    raise ValueError("synthetic lock")
                return self.inner.post(path, command, **kwargs)

        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_depreciation(self.store, "asset-1", 2,
                                               service=FailingOnSecond(self.service))
        self.assertIn("synthetic lock", str(ctx.exception))
        self.assertEqual(asset_loan_store.list_assets(self.store)[0]["posted_years"], [1])
        self.assertEqual(len(read_postings(self.store)), 1)

    def test_old_saved_asset_without_posting_fields_loads(self):
        old = {"asset_id": "old-1", "description": "Old machine", "acquisition_date": "2026-01-15",
               "placed_in_service": "2026-02-01", "cost": "100.00", "salvage": "0.00",
               "useful_life_years": 1, "depreciable": True, "depreciable_reason": "Policy",
               "business_use_pct": "100", "improvements": []}
        update_group(self.store, "assets", list, lambda _old: ([old], None))
        loaded = asset_loan_store.list_assets(self.store)[0]
        self.assertEqual((loaded["asset_account_id"], loaded["accumulated_account_id"],
                          loaded["expense_account_id"], loaded["posted_years"]), ("", "", "", []))
        self.assertEqual(loaded["schedule"][0]["amount"], "100.00")
        # invalid posting account text is refused on save
        with self.assertRaises(AssetStoreError):
            asset_loan_store.add_asset(self.store, asset_fields(asset_account_id="x" * 129))


class LoanPostingTests(PostingCase):
    def test_loan_payments_post_principal_interest_and_payment(self):
        loan = asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        result = asset_loan_store.post_loan_payments(self.store, "loan-1", 2, service=self.service)
        self.assertEqual((result["posted"], result["already_posted"], result["total"]), (2, 0, D("2065.60")))
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 2)
        self.assertEqual(postings[0]["splits"],
                         [[LIABILITY, "972.80"], [EXPENSE, "60.00"], [BANK, "-1032.80"]])
        self.assertEqual(postings[0]["posted_on"], "2026-01-01")
        self.assertEqual(postings[0]["description"], "Loan payment: Synthetic loan period 1 of 12")
        self.assertEqual(postings[1]["posted_on"], "2026-02-01")
        saved = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual(saved["posted_periods"], [1, 2])
        self.assertAlmostEqual(float(sum(D(p["splits"][0][1]) + D(p["splits"][1][1]) + D(p["splits"][2][1])
                                       for p in postings)), 0.0)
        self.assertEqual(loan["posted_periods"], [])

    def test_zero_interest_omits_interest_split(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="free", principal="100.00",
                                                          annual_rate="0", periods=2))
        asset_loan_store.post_loan_payments(self.store, "free", 1, service=self.service)
        self.assertEqual(read_postings(self.store)[0]["splits"],
                         [[LIABILITY, "50.00"], [BANK, "-50.00"]])

    def test_month_end_clamping_and_idempotency(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1", start_date="2026-01-31",
                                                          periods=3))
        asset_loan_store.post_loan_payments(self.store, "loan-1", 3, service=self.service)
        dates = [p["posted_on"] for p in read_postings(self.store)]
        self.assertEqual(dates, ["2026-01-31", "2026-02-28", "2026-03-31"])
        again = asset_loan_store.post_loan_payments(self.store, "loan-1", 3, service=self.service)
        self.assertEqual((again["posted"], again["already_posted"], again["total"]), (0, 3, D("0.00")))
        self.assertEqual(len(read_postings(self.store)), 3)

    def test_later_period_posts_only_new_rows(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        asset_loan_store.post_loan_payments(self.store, "loan-1", 1, service=self.service)
        later = asset_loan_store.post_loan_payments(self.store, "loan-1", 2, service=self.service)
        self.assertEqual((later["posted"], later["already_posted"]), (1, 1))
        self.assertEqual(later["total"], D("1032.80"))
        self.assertEqual(len(read_postings(self.store)), 2)
        self.assertEqual(asset_loan_store.list_loans(self.store)[0]["posted_periods"], [1, 2])

    def test_refusals_save_nothing_and_post_nothing(self):
        plain = asset_loan_store.add_loan(self.store, loan_fields(loan_id="plain", loan_account_id=""))
        no_start = asset_loan_store.add_loan(self.store, loan_fields(loan_id="no-start", start_date="",
                                                                     loan_account_id=LIABILITY))
        before = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_loan_payments(self.store, "plain", 1, service=self.service)
        self.assertIn("loan liability account", str(ctx.exception))
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_loan_payments(self.store, "plain", 1, service=None)
        self.assertIn("No ledger engine is available", str(ctx.exception))
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.post_loan_payments(self.store, "no-start", 1, service=self.service)
        self.assertIn("start date", str(ctx.exception))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.post_loan_payments(self.store, "missing", 1, service=self.service)
        for bad in (0, 13, "1", True):
            with self.assertRaises(AssetStoreError):
                asset_loan_store.post_loan_payments(self.store, "plain", bad, service=self.service)
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual(plain["posted_periods"], [])

    def test_removal_refused_after_posting(self):
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        asset_loan_store.post_loan_payments(self.store, "loan-1", 1, service=self.service)
        before = self.store.load_records()
        with self.assertRaises(AssetStoreError) as ctx:
            asset_loan_store.remove_loan(self.store, "loan-1")
        self.assertIn("posted payments", str(ctx.exception))
        self.assertEqual(self.store.load_records(), before)

    def test_old_saved_loan_without_posting_fields_loads(self):
        old = {"loan_id": "old-1", "name": "Old loan", "principal": "100.00", "annual_rate": "0",
               "periods": 2, "start_date": "2026-01-01"}
        update_group(self.store, "loans", list, lambda _old: ([old], None))
        loaded = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual((loaded["loan_account_id"], loaded["interest_account_id"],
                          loaded["payment_account_id"], loaded["posted_periods"]), ("", "", "", []))

    def test_round_trip_and_damaged_posted_lists(self):
        asset_loan_store.add_asset(self.store, asset_fields(asset_id="asset-1"))
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-1"))
        asset_loan_store.post_depreciation(self.store, "asset-1", 1, service=self.service)
        asset_loan_store.post_loan_payments(self.store, "loan-1", 1, service=self.service)
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["assets"], state["assets"])
        self.assertEqual(decode_records(text)["loans"], state["loans"])
        self.assertEqual(encode_records(decode_records(text)), text)
        bad = load_state(self.store)
        bad["assets"][0]["posted_years"] = [2, 1]
        self.store.save_records(encode_records(bad))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.list_assets(self.store)
        bad = load_state(self.store)
        bad = {**bad, "assets": state["assets"]}
        bad["loans"][0]["posted_periods"] = [99]
        self.store.save_records(encode_records(bad))
        with self.assertRaises(AssetStoreError):
            asset_loan_store.list_loans(self.store)


if __name__ == "__main__":
    unittest.main()
