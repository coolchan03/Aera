"""Saved loans with rate changes and day-count interest, lender statement tie-out and approved
automatic splits of imported bank payments (M13). Figures are worked out by hand in the comments."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.loans import LoanError, LoanRecord
from aera.ui import entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class TermTests(unittest.TestCase):
    def test_rate_change_resets_the_payment(self):
        # 3,000 at 12% a year (1% a month) over 3 payments: level 3,000 x 0.01 x 1.01^3 / (1.01^3 - 1)
        # = 1,020.07. P1 interest 30.00, principal 990.07, balance 2,009.93.
        # From payment 2 the rate is 24% (2% a month) over 2 payments: 2,009.93 x 0.02 x 1.0404 / 0.0404
        # = 1,035.21. P2 interest 40.20, principal 995.01, balance 1,014.92.
        # P3 interest 20.30, principal 1,014.92, payment 1,035.22.
        loan = LoanRecord("V", "Variable", D("3000.00"), D("0.12"), 3, 12, "2027-02-01",
                          ((2, D("0.24"), "Lender rate notice, Feb 2027"),))
        self.assertEqual([(r.payment, r.interest, r.principal, r.closing_balance) for r in loan.schedule()],
                         [(D("1020.07"), D("30.00"), D("990.07"), D("2009.93")),
                          (D("1035.21"), D("40.20"), D("995.01"), D("1014.92")),
                          (D("1035.22"), D("20.30"), D("1014.92"), D("0.00"))])
        self.assertEqual(LoanRecord.from_dict(loan.to_dict()), loan)
        for bad in (((1, D("0.1"), "x"),), ((2, D("0.1"), ""),), ((2, D("0.1"), "a"), (2, D("0.2"), "b"))):
            with self.subTest(bad=bad), self.assertRaises(LoanError):
                LoanRecord("V", "Variable", D("3000.00"), D("0.12"), 3, 12, "", bad)

    def test_interest_by_actual_days(self):
        # 10,000 at 7.3%, actual/365, from January 1, 2027, payments February 1 and March 1.
        # Level payment 10,000 x r(1+r)^2 / ((1+r)^2 - 1) with r = 7.3%/12 = 5,045.67.
        # P1: 31 days, 10,000 x 7.3% x 31/365 = 62.00; principal 4,983.67; balance 5,016.33.
        # P2: 28 days, 5,016.33 x 7.3% x 28/365 = 28.09; principal 5,016.33; payment 5,044.42.
        loan = LoanRecord("D", "Daily", D("10000.00"), D("0.073"), 2, 12, "2027-02-01", (), 365, "2027-01-01")
        self.assertEqual([(r.payment, r.interest, r.principal) for r in loan.schedule()],
                         [(D("5045.67"), D("62.00"), D("4983.67")), (D("5044.42"), D("28.09"), D("5016.33"))])
        self.assertEqual(LoanRecord.from_dict(loan.to_dict()), loan)
        with self.assertRaises(LoanError):
            LoanRecord("D", "Daily", D("1"), D("0.05"), 2, 12, "2027-02-01", (), 365)
        with self.assertRaises(LoanError):
            LoanRecord("D", "Daily", D("1"), D("0.05"), 2, 12, "2027-02-01", (), 364, "2027-01-01")
        old = {"loan_id": "L", "name": "Old", "principal": "100", "annual_rate": "0.05", "periods": 2}
        self.assertEqual(LoanRecord.from_dict(old).day_basis, 0)


class BooksTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = services.create_company(Path(folder.name) / "Loan.aera", "Loan", ControlledLedgerEngine())
        rows = entry_service.accounts(self.ws)
        ids = {name: identity for identity, name, _kind in rows}
        self.expense = next(i for i, _n, k in rows if k == "EXPENSE")
        self.accounts = {"loan_account": ids["Loans payable"], "interest_account": self.expense,
                         "paid_from": ids["Operating bank"], "fee_account": self.expense,
                         "escrow_account": ids["Equipment"]}
        # 3,000 at 12%, 3 monthly payments: payment 1 is 1,020.07 (interest 30.00, principal 990.07).
        services.save_loan(self.ws, LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))

    def test_statement_tie_out_is_kept(self):
        good = services.reconcile_loan_statement(self.ws, "L-1", 1, interest="30.00", principal="990.07",
                                                 ending_balance="2009.93", statement_date="2027-02-05",
                                                 source="Lender statement Feb 2027")
        self.assertTrue(good["matched"])
        off = services.reconcile_loan_statement(self.ws, "L-1", 2, interest="25.00", principal="1000.00",
                                                statement_date="2027-03-05", source="Lender statement Mar 2027")
        # Schedule P2 at 1%: interest 20.10, principal 999.97, so the lender shows +4.90 and +0.03.
        self.assertEqual(off["differences"], {"interest": "4.90", "principal": "0.03"})
        self.assertEqual(len(services.loan_statements(self.ws, "L-1")), 2)

    def test_import_split_needs_an_approved_rule_and_the_exact_amount(self):
        args = dict(posted_on="2027-02-01", **{k: v for k, v in self.accounts.items()})
        review = services.split_imported_loan_payment(self.ws, "L-1", amount="1045.07", **args)
        self.assertEqual(review["status"], "needs_review")
        self.assertEqual(review["suggestion"]["principal"], D("990.07"))
        # 1,020.07 + 5.00 fee + 20.00 escrow = 1,045.07.
        services.approve_loan_split_rule(self.ws, "L-1", amount="1045.07", fees="5.00", escrow="20.00",
                                         approved_by="Alex", source="Loan agreement, payment section")
        self.assertEqual(services.split_imported_loan_payment(self.ws, "L-1", amount="1045.00", **args)["status"],
                         "needs_review")
        posted = services.split_imported_loan_payment(self.ws, "L-1", amount="1045.07", **args)
        self.assertEqual((posted["status"], posted["number"]), ("posted", 1))
        entry = next(p for p in entry_service.saved_postings(self.ws) if "payment 1 of 3" in p["description"])
        splits = {}
        for account, value in entry["splits"]:
            splits[account] = splits.get(account, D(0)) + D(value)
        # Interest 30.00 and fee 5.00 both go to the chosen expense account here.
        self.assertEqual(splits, {self.accounts["loan_account"]: D("990.07"), self.expense: D("35.00"),
                                  self.accounts["escrow_account"]: D("20.00"),
                                  self.accounts["paid_from"]: D("-1045.07")})
        # Payment 2 (1% on 2,009.93: interest 20.10) plus fees and escrow is 1,045.07 too.
        second = services.split_imported_loan_payment(self.ws, "L-1", amount="1045.07",
                                                      **{**args, "posted_on": "2027-03-01"})
        self.assertEqual((second["status"], second["interest"]), ("posted", D("20.10")))
        with self.assertRaisesRegex(ValueError, "fee account"):
            services.post_loan_payment(self.ws, "L-1", 3, posted_on="2027-04-01", fees="1.00",
                                       loan_account=self.accounts["loan_account"],
                                       interest_account=self.expense, paid_from=self.accounts["paid_from"])



class EditKeepsTermsTests(unittest.TestCase):
    def test_web_edit_keeps_rate_changes_and_day_basis(self):
        from aera.web import _loan_from_body
        saved = LoanRecord("D", "Daily", D("10000.00"), D("0.073"), 2, 12, "2027-02-01",
                           ((2, D("0.08"), "notice"),), 365, "2027-01-01")
        edited = _loan_from_body({**saved.to_dict(), "name": "Daily renamed"})
        self.assertEqual((edited.rate_changes, edited.day_basis, edited.start_date, edited.name),
                         (saved.rate_changes, 365, "2027-01-01", "Daily renamed"))



class BankReviewSplitTests(unittest.TestCase):
    def test_an_imported_loan_payment_is_split_and_matched(self):
        from aera import bank_review
        from aera.storage import CompanyStore
        with tempfile.TemporaryDirectory() as folder:
            ws = services.create_company(Path(folder) / "B.aera", "B", ControlledLedgerEngine())
            rows = entry_service.accounts(ws)
            ids = {name: identity for identity, name, _kind in rows}
            expense = next(i for i, _n, k in rows if k == "EXPENSE")
            services.save_loan(ws, LoanRecord("L-1", "Van", D("3000.00"), D("0.12"), 3, 12, "2027-02-01"))
            data = b"Date,Payee,Amount\n2027-02-01,Van loan,-1020.07\n2027-02-03,Deposit,500.00\n"
            services.import_bank_file(ws, data, "b.csv", bank_account_id=ids["Operating bank"], granted_by="t",
                                      mapping={"name": "b", "fields": {"date": "Date", "payee": "Payee",
                                                                       "amount": "Amount"}})
            loan_line, deposit = [l.provider_id for l in bank_review.read_book(CompanyStore(ws.path)).lines]
            accounts = {"loan_account": ids["Loans payable"], "interest_account": expense}
            review = services.bank_split_loan_payment(ws, loan_line, "L-1", **accounts)
            self.assertEqual(review["status"], "needs_review")  # no approved rule yet
            services.approve_loan_split_rule(ws, "L-1", amount="1020.07", approved_by="Alex", source="Loan agreement")
            posted = services.bank_split_loan_payment(ws, loan_line, "L-1", **accounts)
            self.assertEqual((posted["status"], posted["principal"]), ("posted", D("990.07")))
            line = bank_review.read_book(CompanyStore(ws.path)).line(loan_line)
            self.assertEqual(line.status, "matched")
            with self.assertRaisesRegex(bank_review.BankReviewError, "money in"):
                services.bank_split_loan_payment(ws, deposit, "L-1", **accounts)
            with self.assertRaisesRegex(bank_review.BankReviewError, "already matched"):
                services.bank_split_loan_payment(ws, loan_line, "L-1", **accounts)

            # Voided, the payment is no longer made: the line goes back to review and can be entered again, once.
            services.void_posting(ws, line.command_id, "2027-02-02", "Wrong loan")
            self.assertEqual(bank_review.read_book(CompanyStore(ws.path)).line(loan_line).status, "unmatched")
            again = services.bank_split_loan_payment(ws, loan_line, "L-1", **accounts)
            self.assertEqual((again["status"], again["number"]), ("posted", 1))
            owed = sum(D(v) for p in entry_service.saved_postings(ws) for a, v in p["splits"]
                       if a == accounts["loan_account"])
            self.assertEqual(owed, D("990.07"))


if __name__ == "__main__":
    unittest.main()
