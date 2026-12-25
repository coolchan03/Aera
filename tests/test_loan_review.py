"""Loan payment review: suggestion, schedule beside split, manual override, approval and idempotent posting.

Synthetic data only. These tests use the controlled engine double, not native GnuCash.
"""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import bank_review, loan_review
from aera.loan_review import LoanReviewError
from aera.loans import LoanRecord
from aera.storage import CompanyStore
from aera.ui import entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

MAPPING = {"name": "b", "fields": {"date": "Date", "payee": "Payee", "amount": "Amount"}}
DEFAULT_CSV = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n2027-02-03,Supplies,-25.00\n"


class LoanReviewTests(unittest.TestCase):
    def company(self, csv=DEFAULT_CSV, loan=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ws = services.create_company(Path(folder.name) / "Loan review.aera", "Loan review", ControlledLedgerEngine())
        rows = entry_service.accounts(ws)
        ids = {name: identity for identity, name, _kind in rows}
        expenses = [identity for identity, _name, kind in rows if kind == "EXPENSE"]
        expense = expenses[0]
        services.save_loan(ws, loan or LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
        services.import_bank_file(ws, csv, "b.csv", bank_account_id=ids["Operating bank"], granted_by="Alex",
                                  mapping=MAPPING)
        provider_ids = [line.provider_id for line in bank_review.read_book(CompanyStore(ws.path)).lines]
        accounts = {"loan_account": ids["Loans payable"], "interest_account": expense,
                    "fee_account": expenses[1] if len(expenses) > 1 else expense, "escrow_account": ids["Equipment"]}
        return ws, ids, expense, accounts, provider_ids

    def test_a_loan_like_bank_line_is_suggested_and_other_lines_are_not(self):
        ws, _ids, _expense, _accounts, (loan_line, supplies) = self.company()
        candidates = loan_review.suggest_loans(ws, loan_line)
        self.assertEqual(len(candidates), 1)
        top = candidates[0]
        self.assertEqual((top.loan_id, top.period, top.expected_payment), ("L-1", 1, D("1020.07")))
        self.assertIn("van", top.reason.lower())
        self.assertIn("1020.07", top.reason)
        self.assertEqual(loan_review.suggest_loans(ws, supplies), ())

    def test_review_shows_lender_schedule_and_suggested_split(self):
        ws, _ids, _expense, _accounts, (loan_line, _supplies) = self.company()
        review = loan_review.review_payment(ws, loan_line, "L-1")
        self.assertEqual((review.period, review.mode), (1, "suggested"))
        self.assertTrue(review.needs_approval)
        self.assertTrue(review.can_post, review.blockers)
        self.assertEqual((review.interest, review.principal, review.fees, review.escrow, review.total),
                         (D("30.00"), D("990.07"), D("0.00"), D("0.00"), D("1020.07")))
        self.assertEqual((review.scheduled_interest, review.scheduled_principal, review.scheduled_payment,
                          review.scheduled_balance, review.expected_total),
                         (D("30.00"), D("990.07"), D("1020.07"), D("2009.93"), D("1020.07")))
        self.assertEqual([row["number"] for row in review.schedule], [1, 2, 3])
        self.assertEqual(review.schedule[1]["interest"], D("20.10"))
        self.assertEqual(review.schedule[2]["principal"], D("1009.96"))
        self.assertEqual(review.blockers, ())
        self.assertEqual(review.issue_lines(), [])

    def test_no_split_posts_without_approver_source_and_an_automatic_rule(self):
        ws, _ids, _expense, accounts, (loan_line, _supplies) = self.company()
        with self.assertRaisesRegex(LoanReviewError, "who approved"):
            loan_review.post_payment(ws, loan_line, "L-1", mode="suggested", approved_by="", source="", **accounts)
        with self.assertRaisesRegex(LoanReviewError, "source or reason"):
            loan_review.post_payment(ws, loan_line, "L-1", mode="suggested", approved_by="Alex", source=" ",
                                     **accounts)
        automatic = loan_review.review_payment(ws, loan_line, "L-1", mode="automatic")
        self.assertFalse(automatic.can_post)
        self.assertTrue(automatic.needs_approval)
        self.assertTrue(any("No approved automatic split rule" in item for item in automatic.blockers),
                        automatic.blockers)
        with self.assertRaisesRegex(LoanReviewError, "No approved automatic split rule"):
            loan_review.post_payment(ws, loan_line, "L-1", mode="automatic", approved_by="Alex",
                                     source="Loan agreement", **accounts)
        self.assertEqual(entry_service.saved_postings(ws), [])
        self.assertEqual(loan_review.approval_history(ws, "L-1"), [])

    def test_manual_override_validates_exact_decimals_and_total(self):
        ws, ids, expense, accounts, (loan_line, _supplies) = self.company()
        too_low = loan_review.review_payment(ws, loan_line, "L-1", mode="manual",
                                             manual={"interest": "30.00", "principal": "980.07", "fees": "0",
                                                     "escrow": "0"})
        self.assertFalse(too_low.can_post)
        self.assertTrue(any("must add up to the bank payment 1020.07" in item for item in too_low.blockers),
                        too_low.blockers)
        for bad, wanted in (("30.001", "two decimal"), ("abc", "decimal"), (30.0, "exact decimal"),
                            (-1, "negative")):
            review = loan_review.review_payment(ws, loan_line, "L-1", mode="manual",
                                                manual={"interest": bad, "principal": "990.07", "fees": "0",
                                                        "escrow": "0"})
            self.assertFalse(review.can_post)
            self.assertTrue(any(wanted in item for item in review.blockers), (bad, review.blockers))
        with self.assertRaisesRegex(LoanReviewError, "must add up to the bank payment 1020.07"):
            loan_review.post_payment(ws, loan_line, "L-1", mode="manual",
                                     manual={"interest": "30.00", "principal": "980.00", "fees": "0", "escrow": "0"},
                                     approved_by="Alex", source="Wrong total", **accounts)
        self.assertEqual(entry_service.saved_postings(ws), [])

        manual = {"interest": "25.00", "principal": "995.07", "fees": "0", "escrow": "0"}
        valid = loan_review.review_payment(ws, loan_line, "L-1", mode="manual", manual=manual)
        self.assertTrue(valid.can_post, valid.blockers)
        self.assertTrue(any("differs from the lender schedule" in item for item in valid.warnings), valid.warnings)
        result = loan_review.post_payment(ws, loan_line, "L-1", mode="manual", manual=manual, approved_by="Alex",
                                          source="Lender statement shows different interest", **accounts)
        self.assertEqual((result["status"], result["number"]), ("posted", 1))
        self.assertTrue(result["matched"])
        self.assertTrue(result["tie_out"]["matches_approved_split"], result["tie_out"])
        self.assertTrue(result["tie_out"]["differs_from_schedule"])
        entry = entry_service.saved_postings(ws)[0]
        self.assertEqual({account: D(value) for account, value in entry["splits"]},
                         {ids["Loans payable"]: D("995.07"), expense: D("25.00"),
                          ids["Operating bank"]: D("-1020.07")})
        history = loan_review.approval_history(ws, "L-1")
        self.assertEqual(len(history), 1)
        self.assertEqual((history[0]["mode"], history[0]["approved_by"], history[0]["source"],
                          history[0]["action"]),
                         ("manual", "Alex", "Lender statement shows different interest", "payment_posted"))

    def test_fees_and_escrow_need_their_accounts_and_post_to_them(self):
        csv = b"Date,Payee,Amount\n2027-02-01,Van escrow payment,-1045.07\n"
        ws, ids, expense, accounts, (loan_line,) = self.company(csv=csv)
        review = loan_review.review_payment(ws, loan_line, "L-1", fees="5.00", escrow="20.00")
        self.assertTrue(review.can_post, review.blockers)
        self.assertEqual((review.interest, review.principal, review.fees, review.escrow, review.total),
                         (D("30.00"), D("990.07"), D("5.00"), D("20.00"), D("1045.07")))
        with self.assertRaisesRegex(LoanReviewError, "fee account"):
            loan_review.post_payment(ws, loan_line, "L-1", fees="5.00", escrow="20.00", approved_by="Alex",
                                     source="Loan agreement", loan_account=accounts["loan_account"],
                                     interest_account=expense, fee_account=None, escrow_account=ids["Equipment"])
        with self.assertRaisesRegex(LoanReviewError, "escrow account"):
            loan_review.post_payment(ws, loan_line, "L-1", fees="5.00", escrow="20.00", approved_by="Alex",
                                     source="Loan agreement", loan_account=accounts["loan_account"],
                                     interest_account=expense, fee_account=accounts["fee_account"],
                                     escrow_account=None)
        self.assertEqual(entry_service.saved_postings(ws), [])
        result = loan_review.post_payment(ws, loan_line, "L-1", fees="5.00", escrow="20.00", approved_by="Alex",
                                          source="Loan agreement", **accounts)
        self.assertEqual((result["status"], result["fees"], result["escrow"]), ("posted", D("5.00"), D("20.00")))
        self.assertTrue(result["tie_out"]["matches_approved_split"], result["tie_out"])
        splits = {}
        for account, value in entry_service.saved_postings(ws)[0]["splits"]:
            splits[account] = splits.get(account, D("0")) + D(value)
        expected = {ids["Loans payable"]: D("990.07"), expense: D("30.00"), ids["Equipment"]: D("20.00"),
                    ids["Operating bank"]: D("-1045.07")}
        if accounts["fee_account"] == expense:
            expected[expense] = D("35.00")
        else:
            expected[accounts["fee_account"]] = D("5.00")
        self.assertEqual(splits, expected)

    def test_request_scope_binds_approver_and_actor_to_request_user(self):
        ws, ids, expense, accounts, (loan_line, _supplies) = self.company()
        from aera import security
        with security.request_scope(ws.path, "manager", "webclerk"):
            rule = loan_review.approve_rule(ws, "L-1", period=1, approved_by="Fake Boss",
                                            source="Loan agreement", actor="Fake Boss")
            result = loan_review.post_payment(ws, loan_line, "L-1", mode="automatic", approved_by="Fake Boss",
                                              source="Loan agreement", actor="Fake Boss", **accounts)
        self.assertEqual((rule["approved_by"], result["status"], result["approved_by"]),
                         ("webclerk", "posted", "webclerk"))
        history = loan_review.approval_history(ws, "L-1")
        self.assertEqual([item["approved_by"] for item in history], ["webclerk", "webclerk"])
        self.assertEqual([item["actor"] for item in history], ["webclerk", "webclerk"])

    def test_approved_rule_posts_once_matches_both_sides_and_retry_does_not_post_again(self):
        ws, ids, expense, accounts, (loan_line, _supplies) = self.company()
        rule = loan_review.approve_rule(ws, "L-1", period=1, approved_by="Alex",
                                        source="Loan agreement, payment section")
        self.assertEqual((rule["amount"], rule["snapshot_interest"], rule["snapshot_principal"],
                          rule["snapshot_period"]), ("1020.07", "30.00", "990.07", 1))
        review = loan_review.review_payment(ws, loan_line, "L-1", mode="automatic")
        self.assertTrue(review.rule_matches)
        self.assertTrue(review.can_post, review.blockers)
        self.assertTrue(review.needs_approval)
        result = loan_review.post_payment(ws, loan_line, "L-1", mode="automatic", approved_by="Alex",
                                          source="Loan agreement, payment section", actor="tester", **accounts)
        self.assertEqual((result["status"], result["number"], result["interest"], result["principal"],
                          result["fees"], result["escrow"]),
                         ("posted", 1, D("30.00"), D("990.07"), D("0.00"), D("0.00")))
        self.assertTrue(result["matched"])
        self.assertTrue(result["tie_out"]["matches_approved_split"], result["tie_out"])
        self.assertFalse(result["tie_out"]["differs_from_schedule"])
        book = bank_review.read_book(CompanyStore(ws.path))
        self.assertEqual((book.line(loan_line).status, book.line(loan_line).command_id),
                         ("matched", result["command_id"]))
        self.assertEqual(len(entry_service.saved_postings(ws)), 1)
        self.assertEqual({account: D(value) for account, value in entry_service.saved_postings(ws)[0]["splits"]},
                         {accounts["loan_account"]: D("990.07"), expense: D("30.00"),
                          ids["Operating bank"]: D("-1020.07")})
        again = loan_review.post_payment(ws, loan_line, "L-1", mode="automatic", approved_by="Alex",
                                         source="Loan agreement, payment section", actor="tester", **accounts)
        self.assertEqual(again["status"], "already_posted")
        self.assertEqual(again["command_id"], result["command_id"])
        self.assertEqual(len(entry_service.saved_postings(ws)), 1)
        history = loan_review.approval_history(ws, "L-1")
        self.assertEqual([item["action"] for item in history], ["rule_approved", "payment_posted"])
        self.assertEqual((history[1]["approved_by"], history[1]["source"], history[1]["tie_out_ok"]),
                         ("Alex", "Loan agreement, payment section", True))
        # The existing web/test service path still reads the rule this review saved.
        legacy = services.split_imported_loan_payment(ws, "L-1", amount="1020.07", posted_on="2027-03-01",
                                                      loan_account=accounts["loan_account"],
                                                      interest_account=accounts["interest_account"],
                                                      paid_from=ids["Operating bank"])
        self.assertEqual((legacy["status"], legacy["number"]), ("posted", 2))

    def test_variable_rate_is_shown_and_a_changed_schedule_blocks_automatic(self):
        csv = (b"Date,Payee,Amount\n2027-02-01,Variable payment,-1020.07\n"
               b"2027-03-01,Variable payment,-1035.21\n")
        loan = LoanRecord("V", "Variable", D("3000.00"), D("0.12"), 3, 12, "2027-02-01",
                          ((2, D("0.24"), "Lender rate notice, Feb 2027"),))
        ws, _ids, _expense, accounts, (first_line, second_line) = self.company(csv=csv, loan=loan)
        loan_review.approve_rule(ws, "V", period=1, approved_by="Alex", source="Loan agreement")
        first = loan_review.review_payment(ws, first_line, "V", period=1, mode="automatic")
        self.assertTrue(first.can_post, first.blockers)
        self.assertTrue(any("24%" in note and "Lender rate notice" in note for note in first.notes), first.notes)
        self.assertEqual(first.schedule[1]["rate"], D("0.24"))
        self.assertEqual(first.schedule[1]["payment"], D("1035.21"))
        posted = loan_review.post_payment(ws, first_line, "V", period=1, mode="automatic", approved_by="Alex",
                                          source="Loan agreement", **accounts)
        self.assertEqual(posted["status"], "posted")
        second = loan_review.review_payment(ws, second_line, "V", mode="automatic")
        self.assertEqual(second.period, 2)
        self.assertFalse(second.can_post)
        self.assertTrue(second.needs_approval)
        self.assertTrue(any("no longer matches the schedule" in item and "rate or schedule changed" in item
                            for item in second.blockers), second.blockers)
        self.assertTrue(any("24%" in note for note in second.notes), second.notes)
        suggested = loan_review.review_payment(ws, second_line, "V", mode="suggested")
        self.assertTrue(suggested.can_post, suggested.blockers)
        self.assertTrue(suggested.needs_approval)
        self.assertEqual((suggested.interest, suggested.principal), (D("40.20"), D("995.01")))
        result = loan_review.post_payment(ws, second_line, "V", period=2, mode="suggested", approved_by="Alex",
                                          source="Rate notice, Feb 2027", **accounts)
        self.assertEqual((result["status"], result["number"], result["mode"]), ("posted", 2, "suggested"))
        self.assertTrue(result["tie_out"]["matches_approved_split"], result["tie_out"])
        self.assertEqual(loan_review.approval_history(ws, "V")[-1]["mode"], "suggested")

    def test_wrong_bank_amount_warns_and_duplicate_bank_line_is_flagged(self):
        csv = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.00\n"
        ws, _ids, _expense, accounts, (line,) = self.company(csv=csv)
        loan_review.approve_rule(ws, "L-1", period=1, approved_by="Alex", source="Loan agreement")
        automatic = loan_review.review_payment(ws, line, "L-1", mode="automatic")
        self.assertFalse(automatic.can_post)
        self.assertTrue(any("differs from the approved automatic amount 1020.07" in item
                            for item in automatic.blockers), automatic.blockers)
        suggested = loan_review.review_payment(ws, line, "L-1", mode="suggested")
        self.assertTrue(suggested.can_post, suggested.blockers)
        self.assertTrue(any("0.07 less than the schedule total" in item for item in suggested.warnings),
                        suggested.warnings)
        self.assertEqual((suggested.interest, suggested.principal), (D("30.00"), D("990.00")))
        result = loan_review.post_payment(ws, line, "L-1", mode="suggested", approved_by="Alex",
                                          source="Bank shows 1,020.00", **accounts)
        self.assertTrue(result["tie_out"]["matches_approved_split"], result["tie_out"])
        self.assertTrue(result["tie_out"]["differs_from_schedule"])

        duplicate_csv = (b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n"
                         b"2027-02-01,Van loan,-1020.07\n")
        ws2, _ids2, _expense2, accounts2, (first, second) = self.company(csv=duplicate_csv)
        duplicate = loan_review.review_payment(ws2, first, "L-1")
        self.assertTrue(duplicate.can_post, duplicate.blockers)
        self.assertTrue(any("Possible duplicate import" in item and second in item for item in duplicate.warnings),
                        duplicate.warnings)
        posted = loan_review.post_payment(ws2, first, "L-1", mode="suggested", approved_by="Alex",
                                          source="Loan agreement", **accounts2)
        self.assertEqual(posted["status"], "posted")
        after = loan_review.review_payment(ws2, second, "L-1")
        self.assertFalse(after.can_post)
        self.assertTrue(any("Possible duplicate import" in item and "already matched" in item
                            for item in after.blockers), after.blockers)
        with self.assertRaisesRegex(LoanReviewError, "Possible duplicate import"):
            loan_review.post_payment(ws2, second, "L-1", mode="suggested", approved_by="Alex",
                                     source="Loan agreement", **accounts2)
        self.assertEqual(len(entry_service.saved_postings(ws2)), 1)

    def test_a_posted_period_is_blocked_and_only_the_next_unpaid_one_can_use_a_rule(self):
        csv = (b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n"
               b"2027-03-01,Van loan,-1020.07\n")
        ws, _ids, _expense, accounts, (first, second) = self.company(csv=csv)
        loan_review.approve_rule(ws, "L-1", period=1, approved_by="Alex", source="Loan agreement")
        posted = loan_review.post_payment(ws, first, "L-1", period=1, mode="automatic", approved_by="Alex",
                                          source="Loan agreement", **accounts)
        self.assertEqual(posted["status"], "posted")
        replay = loan_review.review_payment(ws, second, "L-1", period=1)
        self.assertFalse(replay.can_post)
        self.assertTrue(any("Payment 1 is already in the books" in item for item in replay.blockers),
                        replay.blockers)
        skipped = loan_review.review_payment(ws, second, "L-1", period=3, mode="automatic", fees="0", escrow="0")
        self.assertFalse(skipped.can_post)
        self.assertTrue(any("next unpaid payment (payment 2), not payment 3" in item for item in skipped.blockers),
                        skipped.blockers)
        following = loan_review.review_payment(ws, second, "L-1", mode="automatic", fees="0", escrow="0")
        self.assertEqual(following.period, 2)
        self.assertTrue(following.can_post, following.blockers)
        self.assertTrue(following.rule_matches)

    def test_bad_mode_bad_line_and_missing_loan_are_refused(self):
        cs = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n2027-02-05,Deposit,500.00\n"
        ws, _ids, _expense, accounts, (loan_line, deposit) = self.company(csv=cs)
        self.assertEqual(loan_review.suggest_loans(ws, deposit), ())
        with self.assertRaisesRegex(LoanReviewError, "Unknown split mode"):
            loan_review.review_payment(ws, loan_line, "L-1", mode="guess")
        with self.assertRaisesRegex(LoanReviewError, "money leaving"):
            loan_review.review_payment(ws, deposit, "L-1")
        with self.assertRaisesRegex(LoanReviewError, "not in this company"):
            loan_review.review_payment(ws, loan_line, "missing")
        with self.assertRaisesRegex(LoanReviewError, "not in the loan's schedule"):
            loan_review.review_payment(ws, loan_line, "L-1", period=9)
        with self.assertRaisesRegex(LoanReviewError, "who approved"):
            loan_review.post_payment(ws, loan_line, "L-1", mode="suggested", approved_by="", source="x", **accounts)
        with self.assertRaisesRegex(LoanReviewError, "loan account"):
            loan_review.post_payment(ws, loan_line, "L-1", approved_by="Alex", source="Agreement",
                                     loan_account=accounts["interest_account"],
                                     interest_account=accounts["interest_account"],
                                     fee_account=accounts["fee_account"], escrow_account=accounts["escrow_account"])
        self.assertEqual(entry_service.saved_postings(ws), [])


if __name__ == "__main__":
    unittest.main()
