"""Sales tax on invoices: saved totals, old records, posting with the payable account, and PDF text.
Synthetic data only. Posting uses the controlled double from tests/test_arap_posting.py, not native GnuCash."""
import io
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from pypdf import PdfReader

from aera import arap_posting as ap
from aera import document_pdf, party_book, sales_tax_store
from aera.ar_ap import BookError, ReceivablesBook
from aera.company_records import update_group
from aera.models import AccountView
from aera.party_book import RecordError
from aera.storage import CompanyStore

COMPANY = str(uuid4())
CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way", "email": "",
            "phone": "", "default_terms": "Net 30"}
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "", "email": "", "phone": "",
          "default_terms": ""}
PAYABLE_ID = str(uuid4())
ACCOUNTS = (AccountView(str(uuid4()), COMPANY, "USD", 100, "RECEIVABLE"),
            AccountView(str(uuid4()), COMPANY, "USD", 100, "INCOME"),
            AccountView(PAYABLE_ID, COMPANY, "USD", 100, "PAYABLE"),
            AccountView(PAYABLE_ID, COMPANY, "USD", 100, "OTHER"),
            AccountView(str(uuid4()), COMPANY, "USD", 100, "EXPENSE"),
            AccountView(str(uuid4()), COMPANY, "USD", 100, "BANK"))
RATE = {"name": "Synthetic City", "rate_percent": "8.25", "payable_account_id": PAYABLE_ID,
        "source_note": "Synthetic test rate, not a real jurisdiction"}


class FakeService:
    """Stores commands posted; inspects a synthetic book with the given accounts."""

    def __init__(self, accounts=ACCOUNTS):
        self.accounts = accounts
        self.posts = []
        self.generation = 0

    def inspect(self, path):
        snapshot = SimpleNamespace(metadata={"company_id": COMPANY}, generation=self.generation)
        return snapshot, SimpleNamespace(book=SimpleNamespace(accounts=self.accounts))

    def post(self, path, command, *, expected_generation, actor, approved):
        self.posts.append(command)
        self.generation += 1
        return SimpleNamespace(native_transaction_id=str(uuid4()))


def text_of(data):
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


class SalesTaxInvoiceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(self.path, {"company_id": COMPANY, "name": "Synthetic Company", "currency": "USD",
                                        "fraction": 100}, b"synthetic bytes")
        self.store = CompanyStore(self.path)
        self.customer = party_book.save_party(self.store, CUSTOMER)["id"]
        self.vendor = party_book.save_party(self.store, VENDOR)["id"]
        self.rate = sales_tax_store.save_rate(self.store, RATE)
        self.rate_id = self.rate["rate_id"]

    def _rows(self):
        return {r["id"]: r for r in party_book.list_documents(self.store)}

    def test_invoice_with_tax_saves_subtotal_tax_and_total(self):
        doc_id = party_book.create_document(self.store, "AR", self.customer, "200.00", "2026-02-01",
                                            lines=[("Labour", "120.00"), ("Parts", "80.00")],
                                            tax_rate_id=self.rate_id)
        row = self._rows()[doc_id]
        self.assertEqual(row["total"], "216.50")
        self.assertEqual(row["subtotal"], "200.00")
        self.assertEqual(row["tax_amount"], "16.50")
        self.assertEqual(row["tax_rate_id"], self.rate_id)
        self.assertEqual(row["tax_rate_name"], "Synthetic City")
        self.assertEqual(row["tax_rate_percent"], "8.25")
        self.assertEqual(row["lines"], [("Labour", "120.00"), ("Parts", "80.00")])
        history = party_book.party_history(self.store, self.customer)["documents"][0]
        self.assertEqual((history["subtotal"], history["tax_amount"], history["total"]),
                         ("200.00", "16.50", "216.50"))

    def test_lines_add_up_to_the_subtotal_not_the_taxed_total(self):
        with self.assertRaises(RecordError) as raised:
            party_book.create_document(self.store, "AR", self.customer, "200.00", "2026-02-01",
                                       lines=[("A", "216.50")], tax_rate_id=self.rate_id)
        self.assertIn("lines add up to 216.50 but the total is 200.00", str(raised.exception))
        self.assertEqual(self._rows(), {})

    def test_invoice_without_tax_keeps_old_shape(self):
        doc_id = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01")
        row = self._rows()[doc_id]
        self.assertEqual(row["total"], "100.00")
        self.assertEqual(row["subtotal"], "100.00")
        self.assertEqual(row["tax_amount"], "0.00")
        self.assertEqual(row["tax_rate_id"], "")
        saved = ReceivablesBook.from_dict(
            {"documents": [d for d in ReceivablesBook().to_dict()["documents"]] + [{
                "id": "INV-0001", "kind": "AR", "party": self.customer, "posted_on": "2026-02-01",
                "total": "100.00", "payments": [], "credits": [], "refunds": []}], "fees": []})
        self.assertEqual(saved.to_dict()["documents"][0]["total"], "100.00")
        self.assertNotIn("tax_amount", saved.to_dict()["documents"][0])

    def test_bills_cannot_carry_a_tax_rate(self):
        with self.assertRaises(RecordError) as raised:
            party_book.create_document(self.store, "AP", self.vendor, "50.00", "2026-02-01",
                                       tax_rate_id=self.rate_id)
        self.assertIn("invoices only", str(raised.exception))
        self.assertEqual(len(party_book.list_documents(self.store)), 0)

    def test_inactive_or_unknown_rate_is_refused(self):
        sales_tax_store.set_rate_active(self.store, self.rate_id, False)
        with self.assertRaises(RecordError) as raised:
            party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01",
                                       tax_rate_id=self.rate_id)
        self.assertIn("not active", str(raised.exception))
        with self.assertRaises(RecordError):
            party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01",
                                       tax_rate_id="missing")
        self.assertEqual(len(party_book.list_documents(self.store)), 0)

    def test_exempt_customer_refuses_tax_and_expired_certificate_allows_it(self):
        exemption = sales_tax_store.save_exemption(self.store, {
            "customer_id": self.customer, "certificate": "CERT-77", "reason": "Synthetic exemption",
            "expires_on": "2026-01-31"})
        with self.assertRaises(RecordError) as raised:
            party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-01-15",
                                       tax_rate_id=self.rate_id)
        self.assertIn("CERT-77", str(raised.exception))
        doc_id = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01",
                                            tax_rate_id=self.rate_id)
        self.assertEqual(self._rows()[doc_id]["tax_amount"], "8.25")  # 8.25% of 100.00
        self.assertEqual(exemption["certificate"], "CERT-77")

    def test_saved_damaged_tax_is_refused_on_load(self):
        with self.assertRaises(BookError):
            ReceivablesBook.from_dict({"documents": [{
                "id": "INV-0001", "kind": "AR", "party": self.customer, "posted_on": "2026-02-01",
                "total": "110.00", "subtotal": "100.00", "tax_rate_id": "r1", "tax_amount": "8.25",
                "payments": [], "credits": [], "refunds": []}], "fees": []})
        with self.assertRaises(BookError):
            ReceivablesBook.from_dict({"documents": [{
                "id": "INV-0001", "kind": "AR", "party": self.customer, "posted_on": "2026-02-01",
                "total": "108.25", "subtotal": "100.00", "tax_rate_id": "", "tax_amount": "8.25",
                "payments": [], "credits": [], "refunds": []}], "fees": []})

    def test_posting_with_tax_has_three_balanced_splits(self):
        doc_id = party_book.create_document(self.store, "AR", self.customer, "200.00", "2026-02-01",
                                            tax_rate_id=self.rate_id)
        service = FakeService()
        link = ap.post_document(service, str(self.path), doc_id, actor="test")
        self.assertTrue(link.native_transaction_id)
        command = service.posts[0]
        self.assertEqual(command.description, f"Invoice {doc_id}")
        values = {s.account_id: s.value for s in command.splits}
        receivable = next(a.account_id for a in ACCOUNTS if a.account_type == "RECEIVABLE")
        income = next(a.account_id for a in ACCOUNTS if a.account_type == "INCOME")
        self.assertEqual(values, {receivable: "216.50", income: "-200.00", PAYABLE_ID: "-16.50"})
        self.assertEqual(sum(D(s.value) for s in command.splits), D("0.00"))

    def test_no_tax_posting_is_unchanged(self):
        doc_id = party_book.create_document(self.store, "AR", self.customer, "150.00", "2026-02-01")
        service = FakeService()
        ap.post_document(service, str(self.path), doc_id, actor="test")
        command = service.posts[0]
        self.assertEqual(sorted(s.value for s in command.splits), ["-150.00", "150.00"])

    def test_document_command_without_payable_account_is_refused(self):
        doc = {"id": "INV-0001", "kind": "AR", "posted_on": "2026-02-01", "total": "108.25",
               "subtotal": "100.00", "tax_amount": "8.25"}
        from tests.test_arap_posting import FULL
        with self.assertRaises(ap.ArapPostingError) as raised:
            ap.document_command(doc, ap.choose_accounts(FULL), COMPANY)
        self.assertIn("payable account", str(raised.exception))

    def test_posting_refuses_when_rate_is_no_longer_saved(self):
        doc_id = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01",
                                            tax_rate_id=self.rate_id)
        update_group(self.store, "sales_tax", dict, lambda _old: ({"rates": [], "exemptions": []}, None))
        with self.assertRaises(ap.ArapPostingError) as raised:
            ap.post_document(FakeService(), str(self.path), doc_id, actor="test")
        self.assertIn("no longer saved", str(raised.exception))

    def test_invoice_pdf_shows_subtotal_sales_tax_and_total(self):
        doc_id = party_book.create_document(self.store, "AR", self.customer, "200.00", "2026-02-01",
                                            lines=[("Labour", "200.00")], tax_rate_id=self.rate_id)
        document = self._rows()[doc_id]
        party = next(p for p in party_book.list_parties(self.store) if p["id"] == self.customer)
        text = text_of(document_pdf.invoice_pdf("Synthetic Company", document, party))
        for expected in ("Subtotal", "200.00", "Sales tax (Synthetic City 8.25%)", "16.50", "216.50"):
            self.assertIn(expected, text)
        plain = {"id": "INV-0002", "number": "INV-0002", "kind": "AR", "posted_on": "2026-02-01",
                 "total": "50.00", "balance": "50.00"}
        plain_text = text_of(document_pdf.invoice_pdf("Synthetic Company", plain, party))
        self.assertNotIn("Subtotal", plain_text)
        self.assertNotIn("Sales tax", plain_text)


if __name__ == "__main__":
    unittest.main()
