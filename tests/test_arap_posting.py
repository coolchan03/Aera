"""Invoice, bill and payment posting rules. Controlled doubles only: these do NOT verify the native ledger.
Native round trips live in tests/test_native_arap.py (AERA_RUN_NATIVE=1)."""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from uuid import uuid4

from aera import arap_posting as ap
from aera import party_book
from aera.engine import NativeRuntimeUnavailable
from aera.models import AccountView
from aera.storage import CompanyStore

COMPANY = str(uuid4())


def native_accounts(*types):
    accounts = []
    for index, account_type in enumerate(types):
        accounts.append(AccountView(str(uuid4()), COMPANY, "USD", 100, account_type))
    return tuple(accounts)


FULL = native_accounts("RECEIVABLE", "PAYABLE", "INCOME", "EXPENSE", "BANK")


class FakeService:
    """Mimics CompanyService.post idempotency: same command id returns the stored receipt."""

    def __init__(self, accounts=FULL, unavailable=False):
        self.accounts = accounts
        self.unavailable = unavailable
        self.posts = []
        self.receipts = {}
        self.generation = 0

    def inspect(self, path):
        if self.unavailable:
            raise NativeRuntimeUnavailable("no engine")
        snapshot = SimpleNamespace(metadata={"company_id": COMPANY}, generation=self.generation)
        return snapshot, SimpleNamespace(book=SimpleNamespace(accounts=self.accounts))

    def post(self, path, command, *, expected_generation, actor, approved):
        if command.command_id in self.receipts:
            return self.receipts[command.command_id]
        if expected_generation != self.generation:
            raise AssertionError("stale generation")
        self.posts.append(command)
        receipt = SimpleNamespace(native_transaction_id=str(uuid4()))
        self.receipts[command.command_id] = receipt
        self.generation += 1
        return receipt


def company(folder):
    path = Path(folder) / "Synthetic.aera"
    CompanyStore.create(path, {"company_id": COMPANY, "name": "Synthetic", "currency": "USD",
                               "fraction": 100}, b"synthetic-payload")
    store = CompanyStore(path)
    customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic customer"})
    vendor = party_book.save_party(store, {"kind": "vendor", "name": "Synthetic vendor"})
    return path, customer, vendor


class CommandRuleTests(unittest.TestCase):
    def test_missing_account_type_is_named_and_nothing_is_created(self):
        accounts = native_accounts("RECEIVABLE", "PAYABLE", "INCOME", "BANK")
        with self.assertRaises(ap.ArapPostingError) as raised:
            ap.choose_accounts(accounts)
        self.assertIn("EXPENSE", str(raised.exception))
        self.assertIn("Nothing was posted", str(raised.exception))

    def test_invoice_is_dr_receivable_cr_income(self):
        accounts = ap.choose_accounts(FULL)
        doc = {"id": "INV-0001", "kind": "AR", "posted_on": "2026-03-01", "total": "125.2"}
        command = ap.document_command(doc, accounts, COMPANY)
        values = {s.account_id: s.value for s in command.splits}
        self.assertEqual(values, {accounts["receivable"]: "125.20", accounts["income"]: "-125.20"})
        self.assertEqual(command.command_id, ap.document_command(doc, accounts, COMPANY).command_id)

    def test_bill_is_dr_expense_cr_payable(self):
        accounts = ap.choose_accounts(FULL)
        doc = {"id": "BILL-0001", "kind": "AP", "posted_on": "2026-03-01", "total": "40.00"}
        command = ap.document_command(doc, accounts, COMPANY)
        values = {s.account_id: s.value for s in command.splits}
        self.assertEqual(values, {accounts["expense"]: "40.00", accounts["payable"]: "-40.00"})

    def test_payments_are_dr_bank_cr_ar_and_dr_ap_cr_bank(self):
        accounts = ap.choose_accounts(FULL)
        inv = {"id": "INV-0001", "kind": "AR"}
        bill = {"id": "BILL-0001", "kind": "AP"}
        receipt = ap.payment_command(inv, "PAY-1", "30.00", "2026-03-05", accounts, COMPANY)
        self.assertEqual({s.account_id: s.value for s in receipt.splits},
                         {accounts["bank"]: "30.00", accounts["receivable"]: "-30.00"})
        paid = ap.payment_command(bill, "PAY-2", "40.00", "2026-03-06", accounts, COMPANY)
        self.assertEqual({s.account_id: s.value for s in paid.splits},
                         {accounts["payable"]: "40.00", accounts["bank"]: "-40.00"})

    def test_money_refuses_sub_cent_zero_and_negative(self):
        for bad in ("1.005", "0", "-3.00", "abc", "NaN"):
            with self.assertRaises(ap.ArapPostingError, msg=bad):
                ap._money(bad)

    def test_ledger_label_shows_id_only_when_native_transaction_exists(self):
        self.assertEqual(ap.ledger_label(None), "pending native")
        link = ap.Link("INV-1", "AR", "INV-1", "", "c", "", "2026-01-01")
        self.assertEqual(ap.ledger_label(link), "pending native")
        link = ap.Link("INV-1", "AR", "INV-1", "", "c", "txn-9", "2026-01-01")
        self.assertEqual(ap.ledger_label(link), "posted native txn-9")


class ValidatorKindTests(unittest.TestCase):
    def test_receivable_lines_need_a_document_posting(self):
        from aera.models import BookView, PostingCommand, SplitInput
        from aera.validation import ValidationError, validate_posting
        book = BookView(COMPANY, "USD", 100, FULL)
        lines = (SplitInput(FULL[0].account_id, "5.00"), SplitInput(FULL[2].account_id, "-5.00"))
        document = PostingCommand(str(uuid4()), COMPANY, "2026-03-01", "USD", "Invoice", lines, "document")
        self.assertEqual(validate_posting(document, book).kind, "document")
        journal = PostingCommand(str(uuid4()), COMPANY, "2026-03-01", "USD", "Journal", lines, "journal")
        with self.assertRaises(ValidationError):
            validate_posting(journal, book)


class ServiceFlowTests(unittest.TestCase):
    def test_invoice_posts_once_and_retry_returns_saved_link(self):
        with tempfile.TemporaryDirectory(prefix="arap-test-") as folder:
            path, customer, _ = company(folder)
            doc_id = party_book.create_document(CompanyStore(path), "AR", customer["id"], "125.20",
                                                "2026-03-01")
            service = FakeService()
            first = ap.post_document(service, path, doc_id, actor="synthetic-test")
            again = ap.post_document(service, path, doc_id, actor="synthetic-test")
            self.assertEqual(first, again)
            self.assertEqual(len(service.posts), 1)
            rows = party_book.list_documents(CompanyStore(path), "AR")
            self.assertEqual(rows[0]["ledger"], f"posted native {first.native_transaction_id}")

    def test_link_lost_after_publish_is_repaired_without_second_post(self):
        with tempfile.TemporaryDirectory(prefix="arap-test-") as folder:
            path, customer, _ = company(folder)
            doc_id = party_book.create_document(CompanyStore(path), "AP", set_vendor(path), "40.00",
                                                "2026-03-01")
            service = FakeService()
            first = ap.post_document(service, path, doc_id, actor="synthetic-test")
            CompanyStore(path)  # link removed to simulate a crash after publish
            from aera.company_records import update_group
            update_group(CompanyStore(path), ap.LINK_GROUP, list, lambda rows: ([], None))
            repaired = ap.post_document(service, path, doc_id, actor="synthetic-test")
            self.assertEqual(repaired.native_transaction_id, first.native_transaction_id)
            self.assertEqual(len(service.posts), 1)

    def test_engine_missing_refuses_and_keeps_record_pending(self):
        with tempfile.TemporaryDirectory(prefix="arap-test-") as folder:
            path, customer, _ = company(folder)
            doc_id = party_book.create_document(CompanyStore(path), "AR", customer["id"], "10.00",
                                                "2026-03-01")
            with self.assertRaises(ap.ArapPostingError) as raised:
                ap.post_document(None, path, doc_id, actor="synthetic-test")
            self.assertIn("pending native", str(raised.exception))
            with self.assertRaises(ap.ArapPostingError):
                ap.post_document(FakeService(unavailable=True), path, doc_id, actor="synthetic-test")
            self.assertEqual(ap.read_links(CompanyStore(path)), {})
            rows = party_book.list_documents(CompanyStore(path), "AR")
            self.assertEqual(rows[0]["ledger"], "pending native")

    def test_payment_needs_posted_document_and_posts_once(self):
        with tempfile.TemporaryDirectory(prefix="arap-test-") as folder:
            path, customer, _ = company(folder)
            store = CompanyStore(path)
            doc_id = party_book.create_document(store, "AR", customer["id"], "100.00", "2026-03-01")
            payment_id = party_book.record_payment(CompanyStore(path), doc_id, "60.00", "2026-03-04")
            service = FakeService()
            with self.assertRaises(ap.ArapPostingError):
                ap.post_payment(service, path, doc_id, payment_id, actor="synthetic-test")
            ap.post_document(service, path, doc_id, actor="synthetic-test")
            ap.post_payment(service, path, doc_id, payment_id, actor="synthetic-test")
            ap.post_payment(service, path, doc_id, payment_id, actor="synthetic-test")
            self.assertEqual(len(service.posts), 2)
            self.assertEqual(service.posts[1].splits[0].value, "60.00")


def set_vendor(path):
    return party_book.save_party(CompanyStore(path), {"kind": "vendor", "name": "Second vendor"})["id"]


if __name__ == "__main__":
    unittest.main()
