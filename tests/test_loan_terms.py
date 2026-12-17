"""Loan interest methods, lender statements, revised terms and durable reopen (M13).

Expected amounts are worked out by hand in the comments, or with the plain
annuity formula in floating point, never by the code under test.
"""
from contextlib import closing
from datetime import date
from decimal import Decimal
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from aera.loans import LoanError, LoanSchedule, SQLiteLoanStore, level_payment


def monthly_loan():
    # 12,000 at 12% a year, 1% a month, compounding each period.
    return LoanSchedule("truck", "12000.00", "12.00", 12)


class LevelPaymentTests(unittest.TestCase):
    def test_level_payments_match_the_annuity_formula(self):
        # 200,000 x 0.005 / (1 - 1.005^-360) = 1,199.101 -> 1,199.10.
        self.assertEqual(level_payment("200000.00", "6.00", 12, 360), "1199.10")
        # 12,000 x 0.01 / (1 - 1.01^-12) = 1,066.185 -> 1,066.19.
        self.assertEqual(level_payment("12000.00", "12.00", 12, 12), "1066.19")
        # No interest: 10,000 / 12 = 833.333 -> 833.33.
        self.assertEqual(level_payment("10000.00", "0", 12, 12), "833.33")
        for args in (("0", "5", 12, 12), ("100", "5", 12, 0), ("100", "5", 0, 12), ("100", "-1", 12, 12)):
            with self.subTest(args=args), self.assertRaises(LoanError):
                level_payment(*args)


class SimpleDailyInterestTests(unittest.TestCase):
    def test_interest_follows_actual_days_and_rate_changes(self):
        loan = LoanSchedule("car", "10000.00", "7.30", 12, interest_method="simple_daily",
                            start_date=date(2026, 1, 1))
        with self.assertRaisesRegex(LoanError, "before the loan starts"):
            loan.apply_payment(date(2025, 12, 31), "500.00", "early")
        # Jan 1 to Feb 1 is 31 days: 10,000 x 7.3% x 31 / 365 = 62.00.
        first = loan.apply_payment(date(2026, 2, 1), "500.00", "p1")
        self.assertEqual((first.interest, first.principal, loan.principal), ("62.00", "438.00", "9562.00"))
        # Feb 1 to Mar 1 is 28 days: 9,562 x 7.3% x 28 / 365 = 53.5472 -> 53.55.
        second = loan.apply_payment(date(2026, 3, 1), "500.00", "p2")
        self.assertEqual((second.interest, loan.principal), ("53.55", "9115.55"))
        # The rate drops to 3.65% from March 15. 14 days at 7.3% on 9,115.55 = 25.52354,
        # then 17 days at 3.65% = 15.496435; together 41.019975 -> 41.02.
        loan.set_rate(date(2026, 3, 15), "3.65", "rate-notice-march")
        self.assertEqual(loan.suggest_allocation(date(2026, 4, 1), "500.00")["interest"], "41.02")
        # Reversing the March payment means interest runs again from February 1.
        loan.reverse_payment("p2", "p2-reversal", "bank-return-p2")
        self.assertEqual(loan.principal, "9562.00")

    def test_revised_daily_loan_payment_repays_without_a_hidden_balloon(self):
        loan = LoanSchedule("car", "1000.00", "36.50", 12, interest_method="simple_daily",
                            start_date=date(2026, 1, 1))
        # 36.5% a year is 1.00 a day on 1,000. Payment P on Jan 31 pays 30.00 of interest,
        # leaving 1,030 - P. Feb 28 is 28 more days, so P must cover (1,030 - P) x 1.028:
        # P = 1,058.84 / 2.028 = 522.1105. At 522.11 the balance is 507.89 and interest
        # 507.89 x 0.028 = 14.22, so 522.11 clears it; at 522.10 it would leave 0.02.
        revision = loan.revise_terms(revision_id="r1", effective_on=date(2026, 1, 1),
                                     first_payment_on=date(2026, 1, 31), source_id="mod",
                                     reason="Two payment payoff", term_periods=2)
        self.assertEqual(revision["scheduled_payment"], "522.11")
        rows = revision["projection"]
        self.assertEqual([(row["interest"], row["payment"]) for row in rows],
                         [("30.00", "522.11"), ("14.22", "522.11")])
        self.assertEqual(rows[-1]["remaining_principal"], "0.00")

    def test_a_rate_can_follow_a_reversed_payment(self):
        loan = monthly_loan()
        loan.apply_payment(date(2026, 2, 1), "1066.19", "feb")
        loan.apply_payment(date(2026, 3, 1), "1066.19", "mar")
        loan.reverse_payment("mar", "mar-reversal", "bank-return")
        # The live payments end on Feb 1, so a rate from Feb 15 is allowed.
        record = loan.set_rate(date(2026, 2, 15), "6.00", "rate-notice")
        self.assertEqual(record["annual_rate_percent"], "6.00")

    def test_a_simple_interest_loan_needs_its_start_date(self):
        with self.assertRaises(LoanError):
            LoanSchedule("car", "1000.00", "5", 12, interest_method="simple_daily")
        with self.assertRaises(LoanError):
            LoanSchedule("car", "1000.00", "5", 12, interest_method="rule_of_78")


class LenderStatementTests(unittest.TestCase):
    def paid_loan(self):
        loan = monthly_loan()
        # Payment 1: 12,000 x 1% = 120.00 interest, 946.19 principal, 11,053.81 left.
        loan.apply_payment(date(2026, 2, 1), "1066.19", "feb", source_id="bank-feb")
        # Payment 2 includes 200.00 escrow: 11,053.81 x 1% = 110.5381 -> 110.54 interest;
        # 1,266.19 - 110.54 - 200.00 = 955.65 principal; 10,098.16 left.
        loan.apply_payment(date(2026, 3, 1), "1266.19", "mar", escrow="200.00", source_id="bank-mar")
        return loan

    def test_matching_statement_reconciles(self):
        result = self.paid_loan().reconcile_lender_statement([
            {"payment_id": "feb", "interest": "120.00", "principal": "946.19", "fee": "0",
             "escrow": "0", "ending_balance": "11053.81"},
            {"payment_id": "mar", "interest": "110.54", "principal": "955.65", "fee": "0",
             "escrow": "200.00", "ending_balance": "10098.16"}])
        self.assertTrue(result["reconciled"])

    def test_differences_and_missing_payments_are_named(self):
        result = self.paid_loan().reconcile_lender_statement([
            {"payment_id": "mar", "interest": "110.53", "principal": "955.66", "fee": "0",
             "escrow": "200.00", "ending_balance": "10098.15"},
            {"payment_id": "apr", "interest": "1", "principal": "1", "fee": "0", "escrow": "0"}])
        self.assertFalse(result["reconciled"])
        march, april = result["lines"]
        self.assertEqual(set(march["differences"]), {"interest", "principal", "ending_balance"})
        self.assertEqual(march["differences"]["interest"], {"statement": "110.53", "recorded": "110.54"})
        self.assertEqual(april["differences"], {"payment": "not applied in Aera"})
        self.assertEqual(result["payments_missing_from_statement"], ("feb",))
        with self.assertRaises(LoanError):
            self.paid_loan().reconcile_lender_statement([{"payment_id": "feb"}])

    def test_manual_split_keeps_who_approved_it(self):
        loan = monthly_loan()
        payment = loan.apply_allocated_payment(date(2026, 2, 1), "1100.00", "feb", interest="120.00",
                                               principal="930.00", fee="50.00", approved_by="dana")
        self.assertEqual((payment.allocation, payment.approved_by), ("manual", "dana"))
        self.assertEqual(loan.principal, "11070.00")


class RevisedTermsTests(unittest.TestCase):
    def test_revisions_keep_every_earlier_schedule(self):
        loan = monthly_loan()
        loan.apply_payment(date(2026, 2, 1), "1066.19", "feb")
        with self.assertRaisesRegex(LoanError, "on or before an applied payment"):
            loan.revise_terms(revision_id="r0", effective_on=date(2026, 2, 1), first_payment_on=date(2026, 3, 1),
                              source_id="mod-0", reason="too early", term_periods=11)
        # Refinanced to 6% for the remaining 11 months: 11,053.81 x 0.005 / (1 - 1.005^-11)
        # = 1,035.289 -> 1,035.29. First month's interest 11,053.81 x 0.005 = 55.269 -> 55.27.
        first = loan.revise_terms(revision_id="r1", effective_on=date(2026, 2, 15),
                                  first_payment_on=date(2026, 3, 1), source_id="loan-mod-feb",
                                  reason="Lender lowered the rate", annual_rate_percent="6.00",
                                  term_periods=11)
        self.assertEqual(first["scheduled_payment"], "1035.29")
        self.assertEqual(len(first["projection"]), 11)
        self.assertEqual((first["projection"][0]["interest"], first["projection"][0]["principal"]),
                         ("55.27", "980.02"))
        self.assertEqual(first["projection"][-1]["remaining_principal"], "0.00")
        self.assertEqual(sum(Decimal(row["principal"]) for row in first["projection"]), Decimal("11053.81"))
        payment = loan.apply_payment(date(2026, 3, 1), "1035.29", "mar")
        self.assertEqual(payment.interest, "55.27")
        # A later change to a fixed $500 payment keeps the first revision as it was.
        loan.revise_terms(revision_id="r2", effective_on=date(2026, 3, 10), first_payment_on=date(2026, 4, 1),
                          source_id="hardship-plan", reason="Lower payment agreed", payment_amount="500.00")
        history = loan.term_history
        self.assertEqual([item["revision_id"] for item in history], ["r1", "r2"])
        self.assertEqual(history[0]["projection"], first["projection"])
        self.assertEqual(history[1]["annual_rate_percent"], "6.00")
        with self.assertRaisesRegex(LoanError, "date order"):
            loan.revise_terms(revision_id="r3", effective_on=date(2026, 3, 5), first_payment_on=date(2026, 4, 1),
                              source_id="x", reason="y", payment_amount="400.00")
        with self.assertRaisesRegex(LoanError, "either"):
            loan.revise_terms(revision_id="r3", effective_on=date(2026, 4, 5), first_payment_on=date(2026, 5, 1),
                              source_id="x", reason="y", payment_amount="400.00", term_periods=5)
        # A payment that never covers interest is refused rather than projected forever.
        with self.assertRaises(LoanError):
            loan.revise_terms(revision_id="r3", effective_on=date(2026, 4, 5), first_payment_on=date(2026, 5, 1),
                              source_id="x", reason="y", payment_amount="10.00")
        self.assertEqual(len(loan.term_history), 2)


class DurableLoanTests(unittest.TestCase):
    def test_a_saved_loan_reopens_exactly_and_rejects_stale_or_altered_copies(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "loans.sqlite"
            store = SQLiteLoanStore(path)
            loan = monthly_loan()
            loan.apply_payment(date(2026, 2, 1), "1066.19", "feb", source_id="bank-feb")
            loan.apply_allocated_payment(date(2026, 3, 1), "1100.00", "mar", interest="110.54",
                                         principal="989.46", approved_by="dana")
            loan.reverse_payment("mar", "mar-rev", "bank-return")
            loan.set_rate(date(2026, 3, 20), "10.00", "rate-notice")
            loan.revise_terms(revision_id="r1", effective_on=date(2026, 3, 25), first_payment_on=date(2026, 4, 1),
                              source_id="mod", reason="New term", term_periods=10)
            self.assertEqual(store.save(loan), 1)
            reopened = SQLiteLoanStore(path).load("truck")
            self.assertEqual(reopened.to_payload(), loan.to_payload())
            self.assertEqual(reopened.principal, "11053.81")
            self.assertEqual(reopened.term_history, loan.term_history)
            stale = SQLiteLoanStore(path).load("truck")
            reopened.apply_payment(date(2026, 4, 1), "500.00", "apr")
            self.assertEqual(SQLiteLoanStore(path).save(reopened), 2)
            stale.apply_payment(date(2026, 4, 1), "600.00", "apr-other")
            with self.assertRaisesRegex(LoanError, "reload"):
                SQLiteLoanStore(path).save(stale)
            # A saved split that no longer adds up fails the replay, even with a fresh digest.
            with closing(sqlite3.connect(path)) as connection, connection:
                payload = json.loads(connection.execute("SELECT payload FROM loan_state").fetchone()[0])
                payload["events"][1]["interest"] = "111.54"
                encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
                import hashlib
                connection.execute("UPDATE loan_state SET payload=?, digest=?",
                                   (encoded, hashlib.sha256(encoded.encode()).hexdigest()))
            with self.assertRaises(LoanError):
                SQLiteLoanStore(path).load("truck")
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("UPDATE loan_state SET digest='0'")
            with self.assertRaisesRegex(LoanError, "integrity"):
                SQLiteLoanStore(path).load("truck")
            with self.assertRaisesRegex(LoanError, "not found"):
                SQLiteLoanStore(path).load("other")


if __name__ == "__main__":
    unittest.main()


class LoanLedgerPostingTests(unittest.TestCase):
    def engine(self):
        from uuid import uuid4
        from dataclasses import asdict
        from aera.engine import NativeResult
        from aera.models import AccountView, BookView

        class LoanPostingEngine:
            def __init__(self):
                self.postings = []

            @staticmethod
            def book(metadata):
                company = metadata["company_id"]
                return BookView(company, "USD", 100, tuple(
                    AccountView(code * 32, company, "USD", 100, kind)
                    for code, kind in (("a", "ASSET"), ("b", "BANK"), ("c", "EXPENSE"),
                                       ("d", "LIABILITY"), ("e", "EXPENSE"))))

            def create(self, profile, _template):
                return NativeResult(b"loan-ledger-v1", self.book(asdict(profile)))

            def inspect(self, payload, metadata):
                return NativeResult(payload, self.book(metadata))

            def post(self, payload, metadata, posting):
                self.postings.append(posting)
                return NativeResult(payload + posting.command_id.encode("ascii"),
                                    self.book(metadata), uuid4().hex)

        return LoanPostingEngine()

    def test_principal_reduces_the_loan_and_never_reaches_an_expense(self):
        from aera.company import CompanyService
        engine = self.engine()
        service = CompanyService(engine)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Loans.aera"
            service.create(path, name="Synthetic loan company")
            company_id = service.inspect(path)[0].metadata["company_id"]
            store = SQLiteLoanStore(Path(folder) / "loans.sqlite")
            loan = LoanSchedule("truck", "12000.00", "12.00", 12, company_id=company_id)
            # Interest 1% of 12,000 = 120.00; the 1,100.00 payment less 120.00 interest,
            # 30.00 fee and 200.00 escrow leaves 750.00 of principal.
            loan.apply_payment(date(2026, 2, 1), "1100.00", "feb", fee="30.00", escrow="200.00")
            store.save(loan)
            accounts = dict(cash_account_id="b" * 32, loan_account_id="d" * 32,
                            interest_account_id="c" * 32, fee_account_id="e" * 32,
                            escrow_account_id="a" * 32)
            with self.assertRaisesRegex(ValueError, "loan principal account must be a native"):
                service.post_loan_payment(path, store, "truck", "feb", **{
                    **accounts, "loan_account_id": "e" * 32, "fee_account_id": "c" * 32},
                    expected_generation=0, actor="reviewer", approved=True)
            with self.assertRaisesRegex(LoanError, "own loan account"):
                service.post_loan_payment(path, store, "truck", "feb", **{
                    **accounts, "interest_account_id": "d" * 32},
                    expected_generation=0, actor="reviewer", approved=True)
            with self.assertRaisesRegex(LoanError, "fee account is required"):
                service.post_loan_payment(path, store, "truck", "feb", **{
                    **accounts, "fee_account_id": None},
                    expected_generation=0, actor="reviewer", approved=True)
            with self.assertRaisesRegex(PermissionError, "approval"):
                service.post_loan_payment(path, store, "truck", "feb", **accounts,
                                          expected_generation=0, actor="reviewer", approved=False)
            self.assertEqual(engine.postings, [])
            receipt = service.post_loan_payment(path, store, "truck", "feb", **accounts,
                                                expected_generation=0, actor="reviewer",
                                                approved=True)
            posting = engine.postings[-1]
            lines = {(split.account_id, split.value_minor) for split in posting.splits}
            self.assertEqual(lines, {("d" * 32, 75000), ("c" * 32, 12000),
                                     ("e" * 32, 3000), ("a" * 32, 20000),
                                     ("b" * 32, -110000)})
            self.assertEqual(sum(split.value_minor for split in posting.splits), 0)
            self.assertEqual(posting.posted_on, date(2026, 2, 1))
            saved = store.load("truck")
            self.assertEqual(saved.ledger_receipts["feb"]["command_id"], receipt.command_id)
            # A retry returns the same receipt and posts nothing new.
            again = service.post_loan_payment(path, store, "truck", "feb", **accounts,
                                              expected_generation=receipt.generation,
                                              actor="reviewer", approved=True)
            self.assertEqual(again.command_id, receipt.command_id)
            self.assertEqual(len(engine.postings), 1)
            # A posted payment can't be reversed in the loan alone.
            with self.assertRaisesRegex(LoanError, "reverse the journal"):
                saved.reverse_payment("feb", "feb-reversal", "bank-return")
            # Reversing the posted payment posts the exact inverse, then restores principal.
            reversal = service.reverse_loan_payment(
                path, store, "truck", "feb", reversed_on=date(2026, 2, 10), reversal_id="feb-rev",
                source_id="bank-return", expected_generation=receipt.generation,
                actor="reviewer", approved=True)
            inverse = engine.postings[-1]
            self.assertEqual({(split.account_id, split.value_minor) for split in inverse.splits},
                             {("d" * 32, -75000), ("c" * 32, -12000), ("e" * 32, -3000),
                              ("a" * 32, -20000), ("b" * 32, 110000)})
            self.assertEqual(inverse.posted_on, date(2026, 2, 10))
            reopened = store.load("truck")
            self.assertEqual(reopened.principal, "12000.00")
            self.assertEqual(reopened.ledger_reversals["feb"]["command_id"], reversal.command_id)
            postings = len(engine.postings)
            with self.assertRaisesRegex(LoanError, "already reversed"):
                service.reverse_loan_payment(
                    path, store, "truck", "feb", reversed_on=date(2026, 2, 11), reversal_id="feb-rev-2",
                    source_id="again", expected_generation=reversal.generation,
                    actor="reviewer", approved=True)
            self.assertEqual(len(engine.postings), postings)
            receipt = reversal
            foreign = LoanSchedule("van", "1000.00", "12.00", 12, company_id="another-company")
            foreign.apply_payment(date(2026, 2, 1), "100.00", "feb")
            store.save(foreign)
            with self.assertRaisesRegex(ValueError, "different company"):
                service.post_loan_payment(path, store, "van", "feb", **accounts,
                                          expected_generation=receipt.generation,
                                          actor="reviewer", approved=True)

    def test_a_ledger_receipt_must_match_its_payment(self):
        loan = LoanSchedule("truck", "12000.00", "12.00", 12, company_id="co")
        loan.apply_payment(date(2026, 2, 1), "1066.19", "feb")
        receipt = {"command_id": "c1", "generation": 1, "payload_hash": "h",
                   "native_transaction_id": "t", "posted_on": "2026-02-01", "splits": []}
        with self.assertRaisesRegex(LoanError, "payment date"):
            loan.record_ledger_receipt("feb", {**receipt, "posted_on": "2026-02-02"})
        with self.assertRaisesRegex(LoanError, "unsupported shape"):
            loan.record_ledger_receipt("feb", {"command_id": "c1"})
        loan.record_ledger_receipt("feb", receipt)
        loan.record_ledger_receipt("feb", dict(receipt))
        with self.assertRaisesRegex(LoanError, "different ledger receipt"):
            loan.record_ledger_receipt("feb", {**receipt, "command_id": "c2"})
        restored = LoanSchedule.from_payload(json.loads(json.dumps(loan.to_payload())))
        self.assertEqual(restored.ledger_receipts["feb"]["command_id"], "c1")
        self.assertEqual(restored.company_id, "co")
        with self.assertRaises(LoanError):
            LoanSchedule("x", "1.00", "1", 12, company_id="  ")

    def test_extra_principal_is_paid_from_cash_on_top_of_the_payment(self):
        loan = LoanSchedule("truck", "12000.00", "12.00", 12)
        # Interest 120.00; 1,066.19 less 120.00 is 946.19, plus 500.00 extra = 1,446.19
        # of principal, and cash pays 1,066.19 + 500.00 = 1,566.19.
        loan.apply_payment(date(2026, 2, 1), "1066.19", "feb", extra_principal="500.00")
        lines = loan.payment_journal_splits("feb", cash_account_id="cash", loan_account_id="loan",
                                            interest_account_id="interest")
        self.assertEqual([(account, value) for account, value, _memo in lines],
                         [("loan", "1446.19"), ("interest", "120.00"), ("cash", "-1566.19")])
        self.assertEqual(sum(Decimal(value) for _account, value, _memo in lines), 0)
