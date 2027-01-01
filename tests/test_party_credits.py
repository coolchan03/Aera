"""Vendor and customer credits held on account: recorded, used on any invoice or bill, paid out, and undone."""
import unittest
from decimal import Decimal as D

import test_daily_tasks as daily
from aera import party_book
from aera.company_records import aging_summaries, load_state
from aera.party_book import RecordError
from aera.storage import CompanyStore
from aera.ui import party_credits as pc, services, tax_forms_service

YEAR = ("2026-01-01", "2026-12-31")


class Tests(unittest.TestCase):
    setUp, net, account, document = (daily.Tests.setUp, daily.Tests.net, daily.Tests.account, daily.Tests.document)

    def party(self, kind):
        return next(p["id"] for p in services.list_parties(self.ws) if p["kind"] == kind)

    def report(self, kind, start=YEAR[0], end=YEAR[1]):
        return [list(r) for r in services.run_report(self.ws, kind, start, end).rows]

    def aging(self, kind, as_of):
        totals = aging_summaries(CompanyStore(self.ws.path), as_of)[0 if kind == "AR" else 1]
        return sum((c["total"] for c in totals.values()), D(0))

    def vendor_credit(self, amount="100.00", day="2026-02-10"):
        return pc.record(self.ws, self.party("vendor"), day, amount, self.account("EXPENSE"), "RMA 7")

    def test_one_vendor_credit_covers_part_of_two_bills(self):
        one, two = self.document("AP", "40.00"), self.document("AP", "90.00")
        credit = self.vendor_credit()
        self.assertEqual((self.net("PAYABLE"), self.net("EXPENSE")), (D(-30), D(30)))
        self.assertEqual(self.aging("AP", "2026-02-28"), D(30))  # agrees with the ledger before it is used
        pc.use(self.ws, credit, one, "2026-03-01", "")
        pc.use(self.ws, credit, two, "2026-03-01", "25")
        book = load_state(CompanyStore(self.ws.path))["receivables"]
        self.assertEqual((book.balance(one), book.balance(two), book.credit_open(credit)), (D(0), D(65), D(35)))
        self.assertEqual(self.net("PAYABLE"), D(-30))  # using a credit posts nothing
        self.assertEqual(self.aging("AP", "2026-03-31"), D(30))
        with self.assertRaisesRegex(RecordError, "35.00"):
            pc.use(self.ws, credit, two, "2026-03-02", "36")

    def test_a_credit_after_the_bill_was_paid_and_the_vendor_pays_it_out(self):
        self.document("AP", "40.00")
        credit = self.vendor_credit("60.00")
        pc.pay_out(self.ws, credit, self.account("BANK"), "2026-04-01", "60")
        self.assertEqual((self.net("BANK"), self.net("PAYABLE")), (D(60), D(-40)))
        cash = self.report("cash_basis_profit_and_loss")
        self.assertEqual(cash[-1], ["Net income", "", "60.00"])  # money back on a cost never otherwise paid
        before = self.report("cash_basis_profit_and_loss", end="2026-03-31")
        self.assertEqual(before[-1], ["Net income", "", "0.00"])
        self.assertIn((self.party("vendor"), "2026-04-01", "-60.00"), tax_forms_service.vendor_payments(self.ws))

    def test_cash_basis_counts_only_what_was_paid(self):
        bill = self.document("AP", "100.00")
        credit = self.vendor_credit("25.00")
        pc.use(self.ws, credit, bill, "2026-03-01", "")
        services.record_payment_as(self.ws, bill, "75.00", "2026-03-05", "PAY-1")
        services.post_payment(self.ws, bill, "PAY-1")
        self.assertEqual(self.report("cash_basis_profit_and_loss")[-1], ["Net income", "", "-75.00"])

    def test_overpaid_deposit_is_a_credit_the_customer_can_use(self):
        first = self.document("AR", "100.00")
        made = services.record_deposit(self.ws, self.party("customer"), "130.00", "0", "2026-02-01")
        services.post_deposit(self.ws, made["deposit_id"])
        self.assertEqual((self.net("RECEIVABLE"), self.aging("AR", "2026-02-28")), (D(-30), D(-30)))
        title = lambda: services.run_report(self.ws, "cash_basis_profit_and_loss", *YEAR).title
        self.assertIn("30.00 of customer deposits", title())  # received, but for what is not known
        later = self.document("AR", "50.00", "2026-03-01")
        pc.use(self.ws, made["deposit_id"], later, "2026-03-02", "")
        book = load_state(CompanyStore(self.ws.path))["receivables"]
        self.assertEqual((book.balance(first), book.balance(later)), (D(0), D(20)))
        self.assertEqual(self.net("RECEIVABLE"), D(20))
        self.assertNotIn("deposits", title())
        rows = self.report("customer_statements")
        self.assertEqual(rows[-1][-1], "20.00")

    def test_reports_show_an_unused_credit_once(self):
        bill = self.document("AP", "90.00")
        credit = self.vendor_credit("30.00")
        for used in (False, True):
            if used:
                pc.use(self.ws, credit, bill, "2026-03-01", "")
            self.assertEqual(self.report("open_bills")[-1][-1], "60.00")
            self.assertEqual(self.report("by_vendor")[-1], ["Total", "60.00"])

    def test_undo_takes_it_off_the_bill_then_reverses_the_credit(self):
        bill = self.document("AP", "90.00")
        credit = self.vendor_credit("30.00")
        pc.use(self.ws, credit, bill, "2026-03-01", "")
        with self.assertRaisesRegex(RecordError, "used"):
            pc.cancel(self.ws, credit, "2026-03-05")
        pc.take_back(self.ws, credit)
        self.assertEqual(load_state(CompanyStore(self.ws.path))["receivables"].balance(bill), D(90))
        pc.cancel(self.ws, credit, "2026-03-05")
        self.assertEqual((self.net("PAYABLE"), self.net("EXPENSE")), (D(-90), D(90)))
        self.assertEqual((self.aging("AP", "2026-03-04"), self.aging("AP", "2026-03-05")), (D(60), D(90)))
        self.assertEqual(self.report("cash_basis_profit_and_loss")[-1], ["Net income", "", "0.00"])

    def test_refusals_change_nothing(self):
        bill, invoice = self.document("AP", "90.00"), self.document("AR", "10.00")
        credit = self.vendor_credit("30.00", "2026-02-10")
        for target, day, amount, words in ((invoice, "2026-03-01", "", "another"), (bill, "2026-02-09", "", "before"),
                                           (bill, "2026-03-01", "0", "zero"), ("BILL-9", "2026-03-01", "", "no invoice"),
                                           (bill, "someday", "", "YYYY")):
            with self.subTest(target=target, day=day), self.assertRaisesRegex((RecordError, ValueError), words):
                pc.use(self.ws, credit, target, day, amount)
        with self.assertRaises((RecordError, ValueError)):
            pc.record(self.ws, self.party("vendor"), "2026-02-10", "5", self.account("BANK"), "")
        book = load_state(CompanyStore(self.ws.path))["receivables"]
        self.assertEqual((book.credit_open(credit), book.balance(bill), self.net("PAYABLE")), (D(30), D(90), D(-60)))

    def test_merged_vendors_keep_the_credit(self):
        self.document("AP", "90.00")
        credit, old = self.vendor_credit("30.00"), self.party("vendor")
        new = services.save_party(self.ws, {"kind": "vendor", "name": "Supplier Two"})
        party_book.merge_parties(CompanyStore(self.ws.path), old, new if isinstance(new, str) else new["id"])
        book = load_state(CompanyStore(self.ws.path))["receivables"]
        self.assertEqual([s["party"] for s in book.credit_sources("AP") if s["id"] == credit],
                         [new if isinstance(new, str) else new["id"]])

    def test_screen_records_suggests_and_uses(self):
        bill = self.document("AP", "90.00")
        sheet = pc.PartyCreditsSheet(self.ws)
        sheet.record({"credit": [["Supplier", "2026-02-10", "30.00", self.name("EXPENSE"), "RMA 7"]]})
        loaded = sheet.from_books({})
        self.assertEqual(loaded["use"][0][1], bill)
        loaded["use"][0][2] = "2026-03-01"
        self.assertIn("30.00", sheet.use(loaded))
        row = sheet.compute({})[0]
        self.assertEqual((row[1], row[3:]), ("Supplier", ("30.00", "30.00", "0.00", "0.00")))

    def test_web_credit_note_and_refund_post(self):
        from aera.web_screens import SCREENS
        number = self.document("AR", "100.00")
        screen = SCREENS["credits"]
        done = screen.run(self.ws, "credit", {"row": number, "amount": "10.00", "date": "2026-02-02"}, {}, "admin")
        self.assertIn("posted", done["message"])
        self.assertEqual(self.net("RECEIVABLE"), D(90))
        with self.assertRaisesRegex(ValueError, "no payment"):
            screen.run(self.ws, "refund", {"row": number, "amount": "5.00", "date": "2026-02-02"}, {}, "admin")
        services.record_payment_as(self.ws, number, "90.00", "2026-02-03", "PAY-9")
        services.post_payment(self.ws, number, "PAY-9")
        screen.run(self.ws, "refund", {"row": number, "amount": "5.00", "date": "2026-02-04"}, {}, "admin")
        self.assertEqual((self.net("RECEIVABLE"), self.net("BANK")), (D(5), D(85)))

    def test_web_screen_walks_through_a_credit(self):
        from aera.web_screens import SCREENS
        bill = self.document("AP", "90.00")
        screen = SCREENS["partycredits"]
        row = ["Supplier", "2026-02-10", "30.00", self.name("EXPENSE"), ""]
        self.assertEqual(screen.run(self.ws, "record", {}, {"credit": [row]}, "admin")["tables"], {"credit": []})
        self.assertIn(bill, screen.tables(self.ws)[1]["choices"]["1"])
        screen.run(self.ws, "use", {}, {"use": [["VC-0001", bill, "2026-03-01", ""]]}, "admin")
        undo = {"undo": [["VC-0001", "2026-03-05"]]}
        self.assertIn("is off 1", screen.run(self.ws, "undo", {}, undo, "admin")["message"])
        self.assertIn("cancelled", screen.run(self.ws, "undo", {}, undo, "admin")["message"])
        self.assertEqual(self.net("PAYABLE"), D(-90))


if __name__ == "__main__":
    unittest.main()
