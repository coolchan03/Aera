"""M13 lender statement CSV import and manual/suggested/automatic split posting. Synthetic only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import asset_loan_store
from aera.asset_loan_store import (AssetStoreError, import_loan_statement_csv,
                                   parse_loan_statement_csv, post_loan_import_split)
from aera.company import CompanyService
from aera.models import AccountView, BookView
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = "a" * 32
LIABILITY = "b" * 32
INTEREST = "c" * 32
FEE = "d" * 32
ESCROW = "e" * 32


class LoanImportEngine(DemoEngine):
    @staticmethod
    def view(metadata):
        identity = metadata["company_id"]
        return BookView(identity, "USD", 100, (
            AccountView(BANK, identity, "USD", 100, "BANK"),
            AccountView(LIABILITY, identity, "USD", 100, "LIABILITY"),
            AccountView(INTEREST, identity, "USD", 100, "EXPENSE"),
            AccountView(FEE, identity, "USD", 100, "EXPENSE"),
            AccountView(ESCROW, identity, "USD", 100, "ASSET"),
        ))


def loan_fields(**overrides):
    fields = {"loan_id": "loan-1", "name": "Synthetic loan", "principal": "1000.00",
              "annual_rate": "12", "periods": 4, "start_date": "2026-01-01",
              "loan_account_id": LIABILITY, "interest_account_id": INTEREST,
              "payment_account_id": BANK, "fee_account_id": FEE, "escrow_account_id": ESCROW}
    fields.update(overrides)
    return fields


class LoanImportCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "synthetic.aera"
        self.service = CompanyService(LoanImportEngine())
        self.service.create(self.path, name="Synthetic Loan Import")
        self.store = CompanyStore(self.path)
        asset_loan_store.add_loan(self.store, loan_fields())


class StatementCsvTests(LoanImportCase):
    def test_mapping_and_alias_parser_normalize_rows(self):
        text = ("Payment No,Interest Amount,Principal Amount,Principal Balance,Total Payment\n"
                "1,10.00,250.00,750.00,260.00\n"
                "2,7.50,252.50,497.50,260.00\n")
        rows = parse_loan_statement_csv(text, source="Synthetic lender export")
        self.assertEqual(rows[0], {"period": 1, "interest": "10.00", "principal": "250.00",
                                   "source": "Synthetic lender export", "payment": "260.00",
                                   "closing_balance": "750.00"})
        mapped = parse_loan_statement_csv(
            "No,Int,Prin,ExtraFee,Reserve\n1,10.00,250.00,5.00,20.00\n",
            source="Synthetic mapped export",
            column_map={"period": "No", "interest": "Int", "principal": "Prin",
                        "fees": "ExtraFee", "escrow": "Reserve"})
        self.assertEqual((mapped[0]["fees"], mapped[0]["escrow"]), ("5.00", "20.00"))

    def test_bad_csv_is_refused_without_saving(self):
        before = self.store.load_records()
        cases = (
            ("", "empty"),
            ("period,interest,principal\n", "no data rows"),
            ("period,interest\n1,10.00\n", "missing principal"),
            ("period,interest,principal\n1,10.00,5.00,extra\n", "wrong column count"),
            ("period,interest,principal\n1,10.00,5.00\n1,10.00,5.00\n", "duplicate period"),
            ("period,interest,principal\n1,10.00,-5.00\n", "negative principal"),
            ("period,interest,principal\n1,ten,5.00\n", "not a number"),
        )
        for text, label in cases:
            with self.subTest(label=label), self.assertRaises(AssetStoreError):
                import_loan_statement_csv(self.store, "loan-1", text, source="Synthetic export")
        with self.assertRaises(AssetStoreError):
            import_loan_statement_csv(self.store, "loan-1",
                                      "period,interest,principal\n1,10.00,250.00\n", source="")
        with self.assertRaises(AssetStoreError):
            parse_loan_statement_csv("No,Int,Prin\n1,10,20\n", source="S",
                                     column_map={"period": "Period"})
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])

    def test_statement_csv_import_is_atomic_and_compares_to_schedule(self):
        first, second = asset_loan_store.list_loans(self.store)[0]["schedule"][:2]
        text = ("period,interest,principal,payment,closing_balance\n"
                f"1,{first['interest']},{first['principal']},{first['payment']},{first['closing_balance']}\n"
                f"2,9.00,{second['principal']},{second['payment']},{second['closing_balance']}\n")
        result = import_loan_statement_csv(self.store, "loan-1", text, source="Synthetic bank export")
        self.assertEqual(result["imported"], 2)
        self.assertEqual([check["matched"] for check in result["checks"]], [True, False])
        self.assertEqual(set(result["checks"][1]["differences"]), {"interest"})
        loan = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual(len(loan["statement_history"]), 2)
        self.assertEqual(loan["statement_history"][0]["source"], "Synthetic bank export")
        self.assertEqual(loan["statement_history"][1]["closing_balance"], second["closing_balance"])
        self.assertEqual(set(loan["import_splits"]), set())


class ImportSplitPostingTests(LoanImportCase):
    def test_suggested_and_automatic_need_approval_and_named_approver(self):
        before = self.store.load_records()
        for mode in ("suggested", "automatic"):
            with self.subTest(mode=mode), self.assertRaises(AssetStoreError):
                post_loan_import_split(self.store, "loan-1", 1, mode=mode, source="Synthetic export",
                                       service=self.service)
            with self.assertRaises(AssetStoreError):
                post_loan_import_split(self.store, "loan-1", 1, mode=mode, source="Synthetic export",
                                       approved=True, approved_by="", service=self.service)
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(read_postings(self.store), [])

    def test_suggested_split_posts_principal_interest_fees_escrow_and_retry_is_idempotent(self):
        first = asset_loan_store.list_loans(self.store)[0]["schedule"][0]
        total = D(first["payment"]) + D("5.00") + D("20.00")
        result = post_loan_import_split(
            self.store, "loan-1", 1, mode="suggested", source="Synthetic lender export",
            fees=D("5.00"), escrow=D("20.00"), approved=True, approved_by="Owner",
            service=self.service)
        self.assertTrue(result["posted"])
        self.assertEqual(result["total"], total)
        self.assertEqual(result["plan"]["mode"], "suggested")
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        self.assertEqual(postings[0]["posted_on"], "2026-01-01")
        self.assertEqual(postings[0]["splits"],
                         [[LIABILITY, first["principal"]], [INTEREST, first["interest"]],
                          [FEE, "5.00"], [ESCROW, "20.00"], [BANK, "-" + f"{total:.2f}"]])
        self.assertEqual(sum(D(v) for _, v in postings[0]["splits"]), D("0.00"))
        loan = asset_loan_store.list_loans(self.store)[0]
        self.assertEqual(loan["posted_periods"], [1])
        self.assertEqual(loan["import_splits"][0]["approved_by"], "Owner")
        self.assertEqual(loan["import_splits"][0]["source"], "Synthetic lender export")
        again = post_loan_import_split(
            self.store, "loan-1", 1, mode="suggested", source="Synthetic lender export",
            fees=D("5.00"), escrow=D("20.00"), approved=True, approved_by="Owner",
            service=self.service)
        self.assertEqual((again["posted"], again["already_posted"], again["total"]),
                         (False, True, total))
        self.assertEqual(len(read_postings(self.store)), 1)
        later = asset_loan_store.post_loan_payments(self.store, "loan-1", 2, service=self.service)
        self.assertEqual((later["posted"], later["already_posted"]), (1, 1))
        self.assertEqual(len(read_postings(self.store)), 2)

    def test_automatic_split_with_approval_and_manual_split(self):
        automatic = post_loan_import_split(
            self.store, "loan-1", 1, mode="automatic", source="Synthetic import",
            fees=D("5.00"), escrow=D("0.00"), approved=True, approved_by="Controller",
            service=self.service)
        self.assertTrue(automatic["posted"])
        second = asset_loan_store.list_loans(self.store)[0]["schedule"][1]
        manual_total = D(second["payment"]) + D("10.00")
        manual_principal = manual_total - D("7.00") - D("10.00")
        manual = post_loan_import_split(
            self.store, "loan-1", 2, mode="manual", source="Synthetic manual split",
            fees=D("0.00"), escrow=D("10.00"),
            manual=(D("7.00"), manual_principal, D("0.00"), D("10.00")),
            service=self.service)
        self.assertTrue(manual["posted"])
        self.assertEqual(manual["total"], manual_total)
        self.assertEqual(manual["plan"]["approved_by"], "")
        postings = read_postings(self.store)
        self.assertEqual(postings[1]["posted_on"], "2026-02-01")
        self.assertEqual(postings[1]["splits"],
                         [[LIABILITY, f"{manual_principal:.2f}"], [INTEREST, "7.00"],
                          [ESCROW, "10.00"], [BANK, "-" + f"{manual_total:.2f}"]])

    def test_manual_must_sum_correctly_and_missing_accounts_are_refused(self):
        before = self.store.load_records()
        with self.assertRaises(AssetStoreError):
            post_loan_import_split(self.store, "loan-1", 1, mode="manual", source="Synthetic",
                                   manual=(D("1.00"), D("250.00"), D("0.00"), D("0.00")),
                                   service=self.service)
        with self.assertRaises(AssetStoreError):
            post_loan_import_split(self.store, "loan-1", 1, mode="manual", source="Synthetic",
                                   manual=(D("-1.00"), D("251.00"), D("0.00"), D("0.00")),
                                   service=self.service)
        with self.assertRaises(AssetStoreError):
            post_loan_import_split(self.store, "loan-1", 1, mode="manual", source="",
                                   manual=(D("10.00"), D("250.00"), D("0.00"), D("0.00")),
                                   service=self.service)
        self.assertEqual(self.store.load_records(), before)
        asset_loan_store.add_loan(self.store, loan_fields(loan_id="loan-no-fee", fee_account_id=""))
        first_payment = D(asset_loan_store.list_loans(self.store)[0]["schedule"][0]["payment"])
        with self.assertRaises(AssetStoreError) as ctx:
            post_loan_import_split(self.store, "loan-no-fee", 1, mode="manual",
                                   source="Synthetic", fees=D("5.00"),
                                   manual=(D("10.00"), first_payment - D("10.00"), D("5.00"), D("0.00")),
                                   service=self.service)
        self.assertIn("fee expense account", str(ctx.exception))
        with self.assertRaises(AssetStoreError):
            post_loan_import_split(self.store, "loan-1", 5, mode="suggested", source="Synthetic",
                                   approved=True, approved_by="Owner", service=self.service)
        self.assertEqual(read_postings(self.store), [])


if __name__ == "__main__":
    unittest.main()
