"""AR/AP refunds, dated credits, matching and vendor refund totals. Synthetic records only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from aera import arap_matching, arap_posting as ap, party_book, vendor_tax_store
from aera.company_records import load_state
from aera.engine import NativeResult
from aera.models import AccountView
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore


def make_accounts(company):
    return tuple(AccountView(str(uuid4()), company, "USD", 100, kind)
                 for kind in ("RECEIVABLE", "PAYABLE", "INCOME", "EXPENSE", "BANK"))


class FakeService:
    def __init__(self, company):
        self.company = company
        self.accounts = make_accounts(company)
        self.posts = []
        self.receipts = {}
        self.generation = 0

    def inspect(self, path):
        snapshot = SimpleNamespace(metadata={"company_id": self.company}, generation=self.generation)
        return snapshot, SimpleNamespace(book=SimpleNamespace(accounts=self.accounts))

    def post(self, path, command, *, expected_generation, actor, approved):
        if command.command_id in self.receipts:
            return self.receipts[command.command_id]
        self.posts.append(command)
        receipt = SimpleNamespace(native_transaction_id=str(uuid4()))
        self.receipts[command.command_id] = receipt
        self.generation += 1
        return receipt


class RefundAndCreditTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic.aera"
        self.company = str(uuid4())
        CompanyStore.create(self.path, {"company_id": self.company, "name": "Synthetic",
                                        "currency": "USD", "fraction": 100}, b"payload")
        self.store = CompanyStore(self.path)
        self.service = FakeService(self.company)
        self.customer = party_book.save_party(
            self.store, {"kind": "customer", "name": "Synthetic Customer"})["id"]
        self.vendor = party_book.save_party(
            self.store, {"kind": "vendor", "name": "Synthetic Vendor"})["id"]

    def test_customer_refund_reopens_invoice_and_posts_once(self):
        inv = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-03-01")
        ap.post_document(self.service, self.path, inv, actor="test")
        payment = party_book.record_payment(self.store, inv, "100.00", "2026-03-05")
        ap.post_payment(self.service, self.path, inv, payment, actor="test")
        refund = party_book.record_refund(self.store, inv, payment, "30.00", "2026-03-09")
        self.assertTrue(refund["refund_id"].startswith("REF-"))
        row = next(r for r in party_book.list_documents(self.store) if r["id"] == inv)
        self.assertEqual(row["balance"], "30.00")
        self.assertEqual(row["status"], "partial")
        link = ap.post_refund(self.service, self.path, inv, refund["refund_id"], actor="test")
        self.assertEqual(link.kind, "refund")
        self.assertEqual(ap.post_refund(self.service, self.path, inv, refund["refund_id"],
                                        actor="test"), link)
        command = next(c for c in self.service.posts if c.command_id == link.command_id)
        accounts = ap.choose_accounts(self.service.accounts)
        self.assertEqual({s.account_id: s.value for s in command.splits},
                         {accounts["receivable"]: "30.00", accounts["bank"]: "-30.00"})
        history = party_book.party_history(self.store, self.customer)
        self.assertEqual(history["refunds"][0]["posted_on"], "2026-03-09")
        self.assertIn("posted native", history["refunds"][0]["ledger"])

    def test_credit_date_is_saved_and_credit_posts_with_link(self):
        inv = party_book.create_document(self.store, "AR", self.customer, "80.00", "2026-03-01")
        ap.post_document(self.service, self.path, inv, actor="test")
        credit = party_book.record_credit(self.store, inv, "20.00", "2026-03-10")
        saved = next(d for d in load_state(self.store)["receivables"].to_dict()["documents"]
                     if d["id"] == inv)
        self.assertEqual(saved["credits"][0][2], "2026-03-10")
        link = ap.post_credit(self.service, self.path, inv, credit["credit_id"], actor="test")
        self.assertEqual(link.kind, "credit")
        command = next(c for c in self.service.posts if c.command_id == link.command_id)
        accounts = ap.choose_accounts(self.service.accounts)
        self.assertEqual({s.account_id: s.value for s in command.splits},
                         {accounts["income"]: "20.00", accounts["receivable"]: "-20.00"})
        text = encode_records(load_state(self.store))
        self.assertEqual(decode_records(text)["receivables"].to_dict(), saved_book(self.store))

    def test_refund_without_date_or_unknown_payment_is_refused(self):
        inv = party_book.create_document(self.store, "AR", self.customer, "50.00", "2026-03-01")
        payment = party_book.record_payment(self.store, inv, "50.00", "2026-03-02")
        before = party_book.list_documents(self.store)
        with self.assertRaises(party_book.RecordError):
            party_book.record_refund(self.store, inv, "NO-PAY", "10.00", "2026-03-03")
        with self.assertRaises(party_book.RecordError):
            party_book.record_refund(self.store, inv, payment, "10.00", "bad-date")
        self.assertEqual(party_book.list_documents(self.store), before)

    def test_bill_credit_command_uses_payable_and_expense(self):
        bill = party_book.create_document(self.store, "AP", self.vendor, "100.00", "2026-03-01")
        ap.post_document(self.service, self.path, bill, actor="test")
        credit = party_book.record_credit(self.store, bill, "25.00", "2026-03-12")
        link = ap.post_credit(self.service, self.path, bill, credit["credit_id"], actor="test")
        command = next(c for c in self.service.posts if c.command_id == link.command_id)
        accounts = ap.choose_accounts(self.service.accounts)
        self.assertEqual({s.account_id: s.value for s in command.splits},
                         {accounts["payable"]: "25.00", accounts["expense"]: "-25.00"})

    def test_vendor_1099_total_subtracts_only_dated_same_year_refunds(self):
        bill = party_book.create_document(self.store, "AP", self.vendor, "200.00", "2026-02-01")
        payment = party_book.record_payment(self.store, bill, "150.00", "2026-02-15")
        party_book.record_refund(self.store, bill, payment, "20.00", "2026-03-01")
        party_book.record_refund(self.store, bill, payment, "10.00", "2027-01-05")
        self.assertEqual(vendor_tax_store.paid_by_vendor(self.store, 2026), {self.vendor: D("130.00")})
        self.assertEqual(vendor_tax_store.paid_by_vendor(self.store, 2027), {self.vendor: D("0.00")})

    def test_ap_refund_command_dr_bank_cr_payable(self):
        accounts = ap.choose_accounts(self.service.accounts)
        doc = {"id": "BILL-0001", "kind": "AP"}
        command = ap.refund_command(doc, "REF-1", "15.00", "2026-03-20", accounts, self.company)
        self.assertEqual({s.account_id: s.value for s in command.splits},
                         {accounts["bank"]: "15.00", accounts["payable"]: "-15.00"})


def saved_book(store):
    return load_state(store)["receivables"].to_dict()


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        path = Path(self.folder.name) / "Synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic"}, b"payload")
        self.store = CompanyStore(path)
        self.customer = party_book.save_party(
            self.store, {"kind": "customer", "name": "Synthetic Customer"})["id"]
        self.vendor = party_book.save_party(
            self.store, {"kind": "vendor", "name": "Synthetic Vendor"})["id"]

    def test_unique_competing_and_none_matches(self):
        first = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-03-01")
        unique = arap_matching.match_open_items(self.store, "100.00", "2026-03-02", "AR")
        self.assertEqual(unique.status, "unique")
        self.assertEqual([c["id"] for c in unique.candidates], [first])
        party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-03-02")
        competing = arap_matching.match_open_items(self.store, "100.00", "2026-03-02", "AR")
        self.assertEqual(competing.status, "competing")
        self.assertEqual(len(competing.candidates), 2)
        self.assertEqual(arap_matching.match_open_items(self.store, "99.00", "2026-03-02", "AR").status,
                         "none")
        self.assertEqual(arap_matching.match_candidates(self.store, "100.00", "2026-03-02")["AP"].status,
                         "none")

    def test_paid_documents_leave_open_items_and_bad_input_refused(self):
        inv = party_book.create_document(self.store, "AR", self.customer, "40.00", "2026-03-01")
        party_book.record_payment(self.store, inv, "40.00", "2026-03-02")
        self.assertEqual(arap_matching.open_documents(self.store, "AR"), ())
        self.assertEqual(arap_matching.match_open_items(self.store, "40.00", "2026-03-02", "AR").status,
                         "none")
        with self.assertRaises(arap_matching.MatchingError):
            arap_matching.match_open_items(self.store, "-1", "2026-03-02", "AR")
        with self.assertRaises(arap_matching.MatchingError):
            arap_matching.open_documents(self.store, "XX")


if __name__ == "__main__":
    unittest.main()
