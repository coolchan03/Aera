"""Durable HOA, nonprofit and government fund books posted through CompanyService.

Expected values are worked by hand in each test's comments, not computed by
the code under test.
"""
from datetime import date
from fractions import Fraction
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import NativeResult
from aera.entity_ledgers import (DurableFundBook, DurableGovernmentBook, DurableHoaBook,
                                 EntityLedgerError, EntityLedgerPostingRecoveryRequired,
                                 EntityLedgerService, SQLiteEntityBookStore)
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.validation import ValidationError

OPERATING = "1" * 32
RESERVE = "2" * 32
RECEIVABLE = "3" * 32
ASSESSMENTS = "4" * 32
OPERATING_FUND = "5" * 32
RESERVE_FUND = "6" * 32
WITH_RESTRICTIONS = "7" * 32
WITHOUT_RESTRICTIONS = "8" * 32
RELEASED_WITH = "9" * 32
RELEASED_WITHOUT = "a" * 32
EXPENDITURE = "b" * 32
WATER_CHARGES = "c" * 32
WATER_OPERATIONS = "d" * 32
WATER_CASH = "e" * 32

ACCOUNTS = ((OPERATING, "BANK"), (RESERVE, "BANK"), (RECEIVABLE, "RECEIVABLE"),
            (ASSESSMENTS, "INCOME"), (OPERATING_FUND, "EQUITY"), (RESERVE_FUND, "EQUITY"),
            (WITH_RESTRICTIONS, "INCOME"), (WITHOUT_RESTRICTIONS, "INCOME"),
            (RELEASED_WITH, "INCOME"), (RELEASED_WITHOUT, "INCOME"), (EXPENDITURE, "EXPENSE"),
            (WATER_CHARGES, "INCOME"), (WATER_OPERATIONS, "EXPENSE"), (WATER_CASH, "BANK"))


class LedgerEngine:
    """Controlled native engine that keeps exact transactions per payload."""

    def __init__(self):
        self.postings = []
        self.transactions = {}

    @staticmethod
    def book(company_id):
        return BookView(company_id, "USD", 100, tuple(
            AccountView(account_id, company_id, "USD", 100, kind) for account_id, kind in ACCOUNTS))

    def create(self, profile, _template):
        payload = b"entity-ledger"
        self.transactions[payload] = ()
        return NativeResult(payload, self.book(profile.company_id), details={"transactions": []})

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.book(metadata["company_id"]),
                            details={"transactions": [dict(item) for item in self.transactions[payload]]})

    def post(self, payload, metadata, posting):
        self.postings.append(posting)
        transaction = {
            "id": str(uuid4()), "posted_on": posting.posted_on.isoformat(),
            "currency": posting.currency, "description": posting.description,
            "splits": [{"account_id": split.account_id,
                        "value": {"num": split.value_minor, "denom": 100}, "memo": split.memo}
                       for split in posting.splits]}
        new_payload = payload + posting.command_id.encode("ascii")
        self.transactions[new_payload] = (*self.transactions[payload], transaction)
        return NativeResult(new_payload, self.book(metadata["company_id"]), transaction["id"],
                            {"transactions": list(self.transactions[new_payload])})


class EntityLedgerCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        self.engine = LedgerEngine()
        self.company = CompanyService(self.engine)
        self.path = root / "Entity.aera"
        self.company_store = self.company.create(self.path, name="Entity company")
        self.company_id = self.company_store.read().metadata["company_id"]
        self.store = SQLiteEntityBookStore(root / "entity-books.sqlite")
        self.service = EntityLedgerService(self.company)

    def generation(self):
        return self.company_store.read().generation

    def native_balance(self, account_id):
        snapshot = self.company_store.read()
        total = Fraction(0)
        for transaction in self.engine.transactions[snapshot.native_payload]:
            for split in transaction["splits"]:
                if split["account_id"] == account_id:
                    total += Fraction(split["value"]["num"], split["value"]["denom"])
        return total

    def post_all(self, book):
        return self.service.post_pending(self.path, book, expected_generation=self.generation(),
                                         actor="poster", approved=True)


class DurableHoaLedgerTests(EntityLedgerCase):
    def build(self):
        book = DurableHoaBook.open(self.store, "hoa-main", company_id=self.company_id, create=True)
        book.configure_accounts({"operating_cash": OPERATING, "reserve_cash": RESERVE,
                                 "receivable": RECEIVABLE, "assessment_income": ASSESSMENTS,
                                 "operating_fund_balance": OPERATING_FUND,
                                 "reserve_fund_balance": RESERVE_FUND})
        book.add_owner("O1", "Unit 1")
        book.add_owner("O2", "Unit 2")
        book.assess("A1", "O1", "300.00", "assess-a1", on=date(2026, 1, 1))
        book.assess("A2", "O2", "300.00", "assess-a2", on=date(2026, 1, 1))
        book.assess("A3", "O1", "125.50", "assess-a3", on=date(2026, 2, 1))
        book.record_payment("A1", "300.00", "pay-p1", on=date(2026, 1, 10))
        book.record_payment("A2", "120.00", "pay-p2", on=date(2026, 1, 12))
        book.reverse_payment("pay-p2", "nsf-p2", on=date(2026, 1, 20))
        book.record_payment("A3", "25.50", "pay-p3", on=date(2026, 2, 5))
        book.transfer_to_reserve("R1", "75.00", "reserve-r1", on=date(2026, 1, 31))
        return book

    def test_posts_every_event_and_ties_owner_reserve_and_control_balances(self):
        book = self.build()
        self.assertEqual(len(book.unposted_source_ids), 8)
        receipts = self.post_all(book)
        self.assertEqual(len(receipts), 8)
        self.assertEqual(book.unposted_source_ids, ())
        # Hand-worked: O1 owes 300 - 300 + 125.50 - 25.50 = 100.00; O2 owes 300 - 120 + 120 = 300.00.
        report = self.service.reconcile(self.path, book)
        self.assertTrue(report["reconciled"])
        owners = {row["owner_id"]: row for row in report["owners"]}
        self.assertEqual((owners["O1"]["book_balance"], owners["O1"]["ledger_balance"]),
                         ("100.00", "100.00"))
        self.assertEqual((owners["O2"]["book_balance"], owners["O2"]["ledger_balance"]),
                         ("300.00", "300.00"))
        self.assertEqual(report["reserve"]["ledger_balance"], "75.00")
        self.assertTrue(all(row["tied"] for row in report["control_accounts"]))
        # Native read-back: receivable 300+300+125.50-300-120+120-25.50 = 400.00,
        # operating cash 300+120-120+25.50-75 = 250.50, assessments -725.50,
        # reserve bank 75.00, fund balances +75.00 / -75.00.
        self.assertEqual(self.native_balance(RECEIVABLE), Fraction("400.00"))
        self.assertEqual(self.native_balance(OPERATING), Fraction("250.50"))
        self.assertEqual(self.native_balance(ASSESSMENTS), Fraction("-725.50"))
        self.assertEqual(self.native_balance(RESERVE), Fraction("75.00"))
        self.assertEqual(self.native_balance(OPERATING_FUND), Fraction("75.00"))
        self.assertEqual(self.native_balance(RESERVE_FUND), Fraction("-75.00"))
        self.assertEqual(len(report["source_transaction_ids"]), 8)

    def test_outside_activity_is_reported_on_the_control_account(self):
        book = self.build()
        self.post_all(book)
        self.company.post(self.path, PostingCommand(
            str(uuid4()), self.company_id, "2026-02-10", "USD", "Late fee keyed directly",
            (SplitInput(RECEIVABLE, "10.00", "late fee"), SplitInput(ASSESSMENTS, "-10.00", "late fee"))),
            expected_generation=self.generation(), actor="poster", approved=True)
        report = self.service.reconcile(self.path, book)
        control = {row["role"]: row for row in report["control_accounts"]}
        self.assertFalse(control["receivable"]["tied"])
        self.assertEqual(control["receivable"]["other_activity"], "10.00")
        self.assertTrue(control["reserve_cash"]["tied"])
        self.assertTrue(report["reconciled"])

    def test_reopened_book_replays_rules_and_retries_without_reposting(self):
        book = self.build()
        first = self.service.post_event(self.path, book, "assess-a1",
                                        expected_generation=self.generation(),
                                        actor="poster", approved=True)
        reopened = DurableHoaBook.open(self.store, "hoa-main", company_id=self.company_id)
        self.assertEqual(reopened.owner_balances()["O1"]["balance"], "100.00")
        self.assertEqual(reopened.reserve_summary()["reserve_balance"], "75.00")
        self.assertEqual(reopened.unposted_source_ids[0], "assess-a2")
        retry = self.service.post_event(self.path, reopened, "assess-a1",
                                        expected_generation=0, actor="poster", approved=True)
        self.assertEqual(retry, first)
        self.assertEqual(len(self.engine.postings), 1)
        with self.assertRaises(EntityLedgerError):
            reopened.record_payment("A3", "200.00", "pay-too-much", on=date(2026, 3, 1))
        with self.assertRaises(EntityLedgerError):
            reopened.record_payment("A2", "1.00", "pay-p1", on=date(2026, 3, 1))
        self.assertEqual(reopened.owner_balances()["O2"]["balance"], "300.00")

    def test_interrupted_receipt_save_recovers_the_published_journal(self):
        book = self.build()
        with patch.object(book, "_record_receipt", side_effect=OSError("disk full")):
            with self.assertRaises(EntityLedgerPostingRecoveryRequired) as caught:
                self.service.post_event(self.path, book, "assess-a1",
                                        expected_generation=self.generation(),
                                        actor="poster", approved=True)
        self.assertIsNone(book.ledger_receipt("assess-a1"))
        recovered = self.service.post_event(self.path, book, "assess-a1",
                                            expected_generation=0, actor="poster", approved=True)
        self.assertEqual(recovered, caught.exception.receipt)
        self.assertEqual(len(self.engine.postings), 1)
        self.assertEqual(book.ledger_receipt("assess-a1")["native_receipt"]["native_transaction_id"],
                         recovered.native_transaction_id)

    def test_stale_handle_posting_keeps_the_receipt_after_reload(self):
        book = self.build()
        stale = DurableHoaBook.open(self.store, "hoa-main")
        book.add_owner("O3", "Unit 3")
        receipt = self.service.post_event(self.path, stale, "assess-a1", expected_generation=0,
                                          actor="poster", approved=True)
        self.assertEqual(stale.owner_balances()["O3"]["balance"], "0")
        fresh = DurableHoaBook.open(self.store, "hoa-main")
        self.assertEqual(fresh.ledger_receipt("assess-a1")["native_receipt"]["native_transaction_id"],
                         receipt.native_transaction_id)
        with self.assertRaises(EntityLedgerError):
            book.assess("A9", "O3", "5", "assess-a9", on=date(2026, 3, 1))
        book.reload().assess("A9", "O3", "5", "assess-a9", on=date(2026, 3, 1))
        self.assertEqual(book.owner_balances("O3")["O3"]["balance"], "5")

    def test_posting_order_dates_approval_accounts_and_company_fail_closed(self):
        book = self.build()
        with self.assertRaises(EntityLedgerError):
            self.service.post_event(self.path, book, "pay-p1", expected_generation=0,
                                    actor="poster", approved=True)
        with self.assertRaises(PermissionError):
            self.service.post_event(self.path, book, "assess-a1", expected_generation=0,
                                    actor="poster")
        with self.assertRaises(EntityLedgerError):
            book.record_payment("A3", "1.00", "early", on=date(2026, 1, 31))
        with self.assertRaises(EntityLedgerError):
            book.configure_accounts({"receivable": RECEIVABLE, "operating_fund_balance": OPERATING_FUND})
        bad = DurableHoaBook.open(self.store, "hoa-bad-map", company_id=self.company_id, create=True)
        bad.configure_accounts({"receivable": ASSESSMENTS, "assessment_income": ASSESSMENTS})
        bad.add_owner("O1", "Unit 1")
        bad.assess("A1", "O1", "10.00", "bad-a1", on=date(2026, 1, 1))
        with self.assertRaises(EntityLedgerError):
            self.service.post_event(self.path, bad, "bad-a1", expected_generation=0,
                                    actor="poster", approved=True)
        other = DurableHoaBook.open(self.store, "hoa-other", company_id=str(uuid4()), create=True)
        with self.assertRaises(EntityLedgerError):
            self.service.reconcile(self.path, other)
        with self.assertRaises(EntityLedgerError):
            DurableHoaBook.open(self.store, "hoa-main", company_id=str(uuid4()))
        self.post_all(book)
        with self.assertRaises(EntityLedgerError):
            book.configure_accounts({"operating_cash": RESERVE, "reserve_cash": RESERVE,
                                     "receivable": RECEIVABLE, "assessment_income": ASSESSMENTS,
                                     "operating_fund_balance": OPERATING_FUND,
                                     "reserve_fund_balance": RESERVE_FUND})

    def test_closed_period_blocks_posting(self):
        book = self.build()
        self.company_store.close_period(date(2026, 1, 31), actor="closer",
                                        expected_generation=self.generation())
        with self.assertRaisesRegex(ValidationError, "period is closed"):
            self.service.post_event(self.path, book, "assess-a1", expected_generation=self.generation(),
                                    actor="poster", approved=True)
        self.assertIsNone(book.ledger_receipt("assess-a1"))

    def test_tampering_stale_handles_and_changed_native_journals_are_detected(self):
        book = self.build()
        self.post_all(book)
        stale = DurableHoaBook.open(self.store, "hoa-main")
        book.add_owner("O3", "Unit 3")
        with self.assertRaises(EntityLedgerError):
            stale.add_owner("O4", "Unit 4")
        snapshot = self.company_store.read()
        transactions = self.engine.transactions[snapshot.native_payload]
        transactions[0]["splits"][0]["value"] = {"num": 29999, "denom": 100}
        report = self.service.reconcile(self.path, book)
        self.assertFalse(report["reconciled"])
        self.assertEqual(report["problems"][0][0], "assess-a1")
        with sqlite3.connect(self.store.path) as connection:
            connection.execute("UPDATE entity_book_state SET payload=replace(payload,'300.00','3.00') "
                               "WHERE book_id='hoa-main'")
        with self.assertRaises(EntityLedgerError):
            DurableHoaBook.open(self.store, "hoa-main")

    def test_unposted_events_keep_the_book_unreconciled(self):
        book = self.build()
        self.service.post_event(self.path, book, "assess-a1", expected_generation=0,
                                actor="poster", approved=True)
        report = self.service.reconcile(self.path, book)
        self.assertFalse(report["reconciled"])
        self.assertEqual(len(report["problems"]), 7)
        owners = {row["owner_id"]: row for row in report["owners"]}
        self.assertEqual(owners["O1"]["ledger_balance"], "300.00")
        self.assertFalse(owners["O1"]["matched"])


class DurableFundLedgerTests(EntityLedgerCase):
    def build(self):
        book = DurableFundBook.open(self.store, "np-main", company_id=self.company_id, create=True)
        book.configure_accounts({"cash": OPERATING,
                                 "contributions_with_restrictions": WITH_RESTRICTIONS,
                                 "contributions_without_restrictions": WITHOUT_RESTRICTIONS,
                                 "released_with_restrictions": RELEASED_WITH,
                                 "released_without_restrictions": RELEASED_WITHOUT})
        book.add_fund("GEN", "General", "unrestricted")
        book.add_fund("SCH", "Scholarships", "restricted")
        book.add_fund("BLD", "Building", "restricted")
        book.record_donation("D1", "GEN", "donor-a", "500.00", "gift-d1", on=date(2026, 3, 1))
        book.record_donation("D2", "SCH", "donor-a", "1000.00", "gift-d2", on=date(2026, 3, 2))
        book.record_donation("D3", "BLD", "donor-b", "2500.00", "gift-d3", on=date(2026, 3, 5))
        book.record_donation("D4", "SCH", "donor-b", "400.00", "gift-d4", on=date(2026, 3, 6))
        book.release("D2", "350.00", "Spring tuition", "release-l1", on=date(2026, 3, 15))
        book.release_batch([
            {"donation_id": "D3", "amount": "1000.00", "purpose": "Roof", "source_id": "release-l2"},
            {"donation_id": "D4", "amount": "400.00", "purpose": "Books", "source_id": "release-l3"}],
            on=date(2026, 3, 21))
        book.reverse_release("release-l2", "reverse-l2", on=date(2026, 3, 25))
        return book

    def test_restrictions_funds_and_donors_tie_to_the_ledger(self):
        book = self.build()
        self.post_all(book)
        report = self.service.reconcile(self.path, book)
        self.assertTrue(report["reconciled"])
        funds = {row["fund_id"]: row for row in report["funds"]}
        # SCH: 1,000 + 400 given, 350 + 400 released, 650.00 still restricted.
        self.assertEqual(funds["SCH"]["ledger_restricted_remaining"], "650.00")
        # BLD: 2,500 given, 1,000 released then reversed, 2,500.00 restricted.
        self.assertEqual(funds["BLD"]["ledger_restricted_remaining"], "2500.00")
        self.assertEqual(funds["GEN"]["ledger_donated"], "500.00")
        self.assertEqual(report["net_assets_with_restrictions"]["ledger"], "3150.00")
        donors = {row["donor_id"]: row for row in report["donors"]}
        self.assertEqual((donors["donor-a"]["ledger_donated"], donors["donor-a"]["ledger_released"]),
                         ("1500.00", "350.00"))
        self.assertEqual((donors["donor-b"]["ledger_donated"], donors["donor-b"]["ledger_released"]),
                         ("2900.00", "400.00"))
        # Native: with restrictions -(1000+2500+400) = -3,900; without -500;
        # released with 350+1000+400-1000 = 750; released without -750; cash 4,400.
        self.assertEqual(self.native_balance(WITH_RESTRICTIONS), Fraction("-3900"))
        self.assertEqual(self.native_balance(WITHOUT_RESTRICTIONS), Fraction("-500"))
        self.assertEqual(self.native_balance(RELEASED_WITH), Fraction("750"))
        self.assertEqual(self.native_balance(RELEASED_WITHOUT), Fraction("-750"))
        self.assertEqual(self.native_balance(OPERATING), Fraction("4400"))

    def test_rules_survive_reopen_and_bad_releases_fail_closed(self):
        self.build()
        book = DurableFundBook.open(self.store, "np-main", company_id=self.company_id)
        self.assertEqual(book.fund_summary("SCH")["SCH"]["remaining"], "650.00")
        with self.assertRaises(EntityLedgerError):
            book.release("D1", "10.00", "Unrestricted gift", "release-gen", on=date(2026, 3, 30))
        with self.assertRaises(EntityLedgerError):
            book.release("D2", "10.00", "Before the gift", "release-early", on=date(2026, 3, 1))
        with self.assertRaises(EntityLedgerError):
            book.release("D2", "651.00", "Too much", "release-big", on=date(2026, 3, 30))
        with self.assertRaises(EntityLedgerError):
            book.release_batch([
                {"donation_id": "D2", "amount": "600.00", "purpose": "A", "source_id": "b1"},
                {"donation_id": "D2", "amount": "60.00", "purpose": "B", "source_id": "b2"}],
                on=date(2026, 3, 30))
        self.assertEqual(book.fund_summary("SCH")["SCH"]["remaining"], "650.00")
        with self.assertRaises(EntityLedgerError):
            self.service.post_event(self.path, book, "release-l1", expected_generation=0,
                                    actor="poster", approved=True)


class DurableGovernmentLedgerTests(EntityLedgerCase):
    def build(self):
        book = DurableGovernmentBook.open(self.store, "gov-main", company_id=self.company_id,
                                          create=True)
        book.configure_accounts({
            "funds": {"GF": OPERATING, "WTR": WATER_CASH},
            "activities": {"property-tax-revenue": ASSESSMENTS,
                           "public-safety-expenditure": EXPENDITURE,
                           "water-charges": WATER_CHARGES, "water-operations": WATER_OPERATIONS}})
        book.add_fund("GF", "General fund", "governmental")
        book.add_fund("WTR", "Water utility", "proprietary")
        book.record_activity("G1", "GF", "property-tax-revenue", "10000.00", "levy-g1",
                             on=date(2026, 4, 1))
        book.record_activity_batch([
            {"activity_id": "W1", "fund_id": "WTR", "account": "water-charges",
             "amount": "1800.00", "source_id": "billing-w1"},
            {"activity_id": "W2", "fund_id": "WTR", "account": "water-operations",
             "amount": "950.25", "source_id": "invoice-w2"}], on=date(2026, 4, 12))
        book.record_activity("G2", "GF", "public-safety-expenditure", "3250.75", "payroll-g2",
                             on=date(2026, 4, 15))
        book.record_activity("G3", "GF", "property-tax-revenue", "-200.00", "refund-g3",
                             on=date(2026, 4, 20))
        return book

    def test_fund_activity_and_government_wide_conversion_tie_to_the_ledger(self):
        book = self.build()
        book.reconcile_government_wide("GF", {"property-tax-revenue": "9800.00",
                                              "public-safety-expenditure": "3250.75"},
                                       "conversion-gf", on=date(2026, 4, 30))
        before = self.service.reconcile(self.path, book)
        self.assertFalse(before["reconciled"])
        self.assertFalse(before["government_wide"][0]["ledger_matches_conversion"])
        self.post_all(book)
        book.record_activity("G4", "GF", "property-tax-revenue", "50.00", "levy-g4",
                             on=date(2026, 5, 2))
        self.service.post_event(self.path, book, "levy-g4", expected_generation=self.generation(),
                                actor="poster", approved=True)
        report = self.service.reconcile(self.path, book)
        self.assertTrue(report["reconciled"])
        rows = {(row["fund_id"], row["account"]): row for row in report["activities"]}
        # GF property tax 10,000 - 200 + 50 = 9,850.00; public safety 3,250.75.
        self.assertEqual(rows[("GF", "property-tax-revenue")]["ledger_total"], "9850.00")
        self.assertEqual(rows[("GF", "public-safety-expenditure")]["ledger_total"], "3250.75")
        self.assertEqual(rows[("WTR", "water-operations")]["ledger_total"], "950.25")
        funds = {row["fund_id"]: row for row in report["funds"]}
        # GF cash 10,000 - 3,250.75 - 200 + 50 = 6,599.25; WTR cash 1,800 - 950.25 = 849.75.
        self.assertEqual(funds["GF"]["ledger_cash_change"], "6599.25")
        self.assertEqual(funds["WTR"]["ledger_cash_change"], "849.75")
        self.assertEqual(funds["GF"]["basis"], "modified_accrual")
        conversion = report["government_wide"][0]
        self.assertTrue(conversion["ledger_matches_conversion"])
        self.assertEqual(conversion["activity_after_conversion"], ("levy-g4",))
        self.assertEqual(self.native_balance(ASSESSMENTS), Fraction("-9850"))
        self.assertEqual(self.native_balance(OPERATING), Fraction("6599.25"))
        reopened = DurableGovernmentBook.open(self.store, "gov-main")
        self.assertEqual(len(reopened.reconciliation_history), 1)
        with self.assertRaises(EntityLedgerError):
            reopened.reconcile_government_wide("GF", {"property-tax-revenue": "9850.00",
                                                      "public-safety-expenditure": "3250.75"},
                                               "conversion-again", on=date(2026, 5, 31))

    def test_unmapped_zero_and_self_offsetting_activity_fail_closed(self):
        book = self.build()
        with self.assertRaises(EntityLedgerError):
            book.record_activity("Z", "GF", "property-tax-revenue", "0.00", "zero", on=date(2026, 4, 1))
        book.record_activity("P1", "GF", "parks", "25.00", "parks-1", on=date(2026, 4, 3))
        with self.assertRaises(EntityLedgerError):
            self.service.post_event(self.path, book, "parks-1", expected_generation=0,
                                    actor="poster", approved=True)
        book.configure_accounts({"funds": {"GF": OPERATING, "WTR": WATER_CASH},
                                 "activities": {"property-tax-revenue": ASSESSMENTS,
                                                "public-safety-expenditure": EXPENDITURE,
                                                "water-charges": WATER_CHARGES,
                                                "water-operations": WATER_OPERATIONS,
                                                "parks": OPERATING}})
        with self.assertRaises(EntityLedgerError):
            self.service.post_event(self.path, book, "parks-1", expected_generation=0,
                                    actor="poster", approved=True)
        self.assertEqual(self.engine.postings, [])


if __name__ == "__main__":
    unittest.main()
