"""Purchase tax on bills: a typed percent, account and source; subtotal + tax totals, old records,
posting with the tax account, and PDF text. Synthetic data only. Posting uses a controlled double,
not native GnuCash."""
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
from aera.company_records import load_state
from aera.models import AccountView
from aera.party_book import RecordError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore

COMPANY = str(uuid4())
CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "", "email": "", "phone": "",
            "default_terms": ""}
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "9 Vendor Road", "email": "", "phone": "",
          "default_terms": ""}
TAX_ACCOUNT = str(uuid4())
RECEIVABLE_ID = str(uuid4())
INCOME_ID = str(uuid4())
EXPENSE_ID = str(uuid4())
PAYABLE_ID = str(uuid4())
BANK_ID = str(uuid4())
ACCOUNTS = (AccountView(RECEIVABLE_ID, COMPANY, "USD", 100, "RECEIVABLE"),
            AccountView(INCOME_ID, COMPANY, "USD", 100, "INCOME"),
            AccountView(PAYABLE_ID, COMPANY, "USD", 100, "PAYABLE"),
            AccountView(EXPENSE_ID, COMPANY, "USD", 100, "EXPENSE"),
            AccountView(BANK_ID, COMPANY, "USD", 100, "BANK"),
            AccountView(TAX_ACCOUNT, COMPANY, "USD", 100, "ASSET"))
SOURCE = "Synthetic vendor invoice note, not a real jurisdiction"


class FakeService:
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


class PurchaseTaxBillTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(self.path, {"company_id": COMPANY, "name": "Synthetic Company", "currency": "USD",
                                        "fraction": 100}, b"synthetic bytes")
        self.store = CompanyStore(self.path)
        self.customer = party_book.save_party(self.store, CUSTOMER)["id"]
        self.vendor = party_book.save_party(self.store, VENDOR)["id"]

    def _rows(self):
        return {r["id"]: r for r in party_book.list_documents(self.store)}

    def _bill(self, amount="100.00", percent="8.25", **extra):
        fields = {"purchase_tax_percent": percent, "purchase_tax_account_id": TAX_ACCOUNT,
                  "purchase_tax_source": SOURCE}
        fields.update(extra)
        return party_book.create_document(self.store, "AP", self.vendor, amount, "2026-02-01", **fields)

    def test_bill_with_purchase_tax_computes_tax_half_up_and_total(self):
        doc_id = self._bill("200.00", "8.25", lines=[("Parts", "120.00"), ("Freight", "80.00")])
        row = self._rows()[doc_id]
        self.assertEqual((row["subtotal"], row["purchase_tax_amount"], row["total"]),
                         ("200.00", "16.50", "216.50"))
        self.assertEqual(row["purchase_tax_percent"], "8.25")
        self.assertEqual(row["purchase_tax_account_id"], TAX_ACCOUNT)
        self.assertEqual(row["purchase_tax_source"], SOURCE)
        self.assertEqual(row["tax_rate_id"], "")
        self.assertEqual(row["tax_amount"], "0.00")
        self.assertEqual(row["balance"], "216.50")
        self.assertEqual(row["lines"], [("Parts", "120.00"), ("Freight", "80.00")])
        history = party_book.party_history(self.store, self.vendor)["documents"][0]
        self.assertEqual((history["subtotal"], history["purchase_tax_amount"], history["total"]),
                         ("200.00", "16.50", "216.50"))
        self.assertEqual(history["purchase_tax_source"], SOURCE)

    def test_tax_rounds_half_up_to_cents(self):
        doc_id = self._bill("0.10", "5")
        row = self._rows()[doc_id]
        self.assertEqual((row["purchase_tax_amount"], row["total"]), ("0.01", "0.11"))  # 0.005 rounds up
        small = self._bill("0.01", "1")  # 0.0001 rounds to zero: saved as no tax
        row = self._rows()[small]
        self.assertEqual((row["total"], row["purchase_tax_amount"], row["purchase_tax_percent"]),
                         ("0.01", "0.00", ""))

    def test_lines_add_up_to_the_subtotal_not_the_taxed_total(self):
        with self.assertRaises(RecordError) as raised:
            self._bill("200.00", lines=[("All", "216.50")])
        self.assertIn("lines add up to 216.50 but the total is 200.00", str(raised.exception))
        self.assertEqual(self._rows(), {})

    def test_untaxed_bill_is_unchanged(self):
        doc_id = party_book.create_document(self.store, "AP", self.vendor, "100.00", "2026-02-01")
        row = self._rows()[doc_id]
        self.assertEqual((row["total"], row["subtotal"], row["purchase_tax_amount"]), ("100.00", "100.00", "0.00"))
        saved = ReceivablesBook.from_dict({"documents": [{
            "id": "BILL-0001", "kind": "AP", "party": self.vendor, "posted_on": "2026-02-01",
            "total": "100.00", "payments": [], "credits": [], "refunds": []}], "fees": []})
        document = saved.to_dict()["documents"][0]
        self.assertEqual(document["total"], "100.00")
        self.assertNotIn("purchase_tax_amount", document)
        self.assertNotIn("subtotal", document)

    def test_missing_source_account_and_bad_percent_are_refused(self):
        for kwargs, expected in (({"purchase_tax_source": ""}, "source"),
                                 ({"purchase_tax_source": "   "}, "source"),
                                 ({"purchase_tax_account_id": ""}, "account"),
                                 ({"purchase_tax_percent": "0"}, "above 0"),
                                 ({"purchase_tax_percent": "-2"}, "above 0"),
                                 ({"purchase_tax_percent": "100.5"}, "at most 100"),
                                 ({"purchase_tax_percent": "8.12345"}, "four decimal"),
                                 ({"purchase_tax_percent": "abc"}, "number")):
            with self.assertRaises(RecordError, msg=kwargs) as raised:
                self._bill(**kwargs)
            self.assertIn(expected, str(raised.exception))
        with self.assertRaises(RecordError) as raised:
            party_book.create_document(self.store, "AP", self.vendor, "100.00", "2026-02-01",
                                       purchase_tax_account_id=TAX_ACCOUNT, purchase_tax_source=SOURCE)
        self.assertIn("percent", str(raised.exception))
        self.assertEqual(self._rows(), {})

    def test_source_longer_than_limit_is_refused(self):
        with self.assertRaises(RecordError) as raised:
            self._bill(purchase_tax_source="x" * 201)
        self.assertIn("200", str(raised.exception))
        doc_id = self._bill(purchase_tax_source="x" * 200)
        self.assertEqual(self._rows()[doc_id]["purchase_tax_source"], "x" * 200)

    def test_invoices_refuse_purchase_tax_arguments(self):
        for kwargs in ({"purchase_tax_percent": "5"}, {"purchase_tax_account_id": TAX_ACCOUNT},
                       {"purchase_tax_source": SOURCE}):
            with self.assertRaises(RecordError) as raised:
                party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01", **kwargs)
            self.assertIn("bills only", str(raised.exception))
        self.assertEqual(self._rows(), {})

    def test_round_trip_and_old_saved_records(self):
        doc_id = self._bill("100.00")
        state = load_state(self.store)
        text = encode_records(state)
        decoded = decode_records(text)
        self.assertEqual(decoded["receivables"].to_dict(), state["receivables"].to_dict())
        self.assertEqual(encode_records(decoded), text)
        old = ReceivablesBook.from_dict({"documents": [{
            "id": "BILL-0009", "kind": "AP", "party": self.vendor, "posted_on": "2025-12-01",
            "total": "75.00", "payments": [["PAY-1", "25.00", "2025-12-10"]], "credits": [], "refunds": []}],
            "fees": []})
        row = old.to_dict()["documents"][0]
        self.assertEqual((row["total"], row["kind"]), ("75.00", "AP"))
        self.assertNotIn("purchase_tax_amount", row)
        self.assertEqual(self._rows()[doc_id]["total"], "108.25")

    def test_saved_damaged_purchase_tax_is_refused_on_load(self):
        base = {"id": "BILL-0001", "kind": "AP", "party": self.vendor, "posted_on": "2026-02-01",
                "total": "108.25", "subtotal": "100.00", "purchase_tax_percent": "8.25",
                "purchase_tax_account_id": TAX_ACCOUNT, "purchase_tax_source": SOURCE,
                "purchase_tax_amount": "8.25", "payments": [], "credits": [], "refunds": []}
        for change in ({"total": "110.00"}, {"purchase_tax_source": ""}, {"purchase_tax_account_id": ""},
                       {"purchase_tax_percent": ""}, {"purchase_tax_amount": "not-money"},
                       {"purchase_tax_amount": "0"}, {"kind": "AR"}, {"purchase_tax_source": None}):
            with self.assertRaises(BookError, msg=change):
                ReceivablesBook.from_dict({"documents": [dict(base, **change)], "fees": []})
        with self.assertRaises(BookError):
            ReceivablesBook.from_dict({"documents": [{k: v for k, v in base.items()
                                                      if k != "purchase_tax_source"}], "fees": []})
        with self.assertRaises(BookError):
            ReceivablesBook.from_dict({"documents": [dict(base, tax_rate_id="r1", tax_amount="8.25")],
                                       "fees": []})
        with self.assertRaises(BookError):
            ReceivablesBook.from_dict({"documents": [{"id": "BILL-0002", "kind": "AP", "party": self.vendor,
                                                      "posted_on": "2026-02-01", "total": "100.00",
                                                      "subtotal": "100.00", "payments": [], "credits": [],
                                                      "refunds": []}], "fees": []})

    def test_posting_with_purchase_tax_has_three_balanced_splits(self):
        doc_id = self._bill("200.00")
        service = FakeService()
        link = ap.post_document(service, str(self.path), doc_id, actor="test")
        self.assertTrue(link.native_transaction_id)
        command = service.posts[0]
        self.assertEqual(command.description, f"Bill {doc_id}")
        values = {s.account_id: s.value for s in command.splits}
        self.assertEqual(values, {EXPENSE_ID: "200.00", TAX_ACCOUNT: "16.50", PAYABLE_ID: "-216.50"})
        self.assertEqual(sum(D(s.value) for s in command.splits), D("0.00"))
        self.assertEqual(command.kind, "document")

    def test_untaxed_bill_posting_is_unchanged(self):
        doc_id = party_book.create_document(self.store, "AP", self.vendor, "150.00", "2026-02-01")
        service = FakeService()
        ap.post_document(service, str(self.path), doc_id, actor="test")
        command = service.posts[0]
        self.assertEqual({s.account_id: s.value for s in command.splits},
                         {EXPENSE_ID: "150.00", PAYABLE_ID: "-150.00"})

    def test_document_command_without_tax_account_is_refused(self):
        from tests.test_arap_posting import FULL
        doc = {"id": "BILL-0001", "kind": "AP", "posted_on": "2026-02-01", "total": "108.25",
               "subtotal": "100.00", "purchase_tax_amount": "8.25", "purchase_tax_account_id": ""}
        with self.assertRaises(ap.ArapPostingError) as raised:
            ap.document_command(doc, ap.choose_accounts(FULL), COMPANY)
        self.assertIn("purchase tax has no account", str(raised.exception))

    def test_payment_and_credit_use_taxed_total(self):
        doc_id = self._bill("100.00")
        with self.assertRaises(RecordError):
            party_book.record_payment(self.store, doc_id, "108.26", "2026-02-05")
        party_book.record_payment(self.store, doc_id, "108.25", "2026-02-05")
        row = self._rows()[doc_id]
        self.assertEqual((row["balance"], row["status"]), ("0.00", "paid"))

    def test_bill_pdf_shows_subtotal_purchase_tax_and_total(self):
        doc_id = self._bill("200.00", lines=[("Parts", "200.00")])
        document = self._rows()[doc_id]
        party = next(p for p in party_book.list_parties(self.store) if p["id"] == self.vendor)
        text = " ".join(text_of(document_pdf.invoice_pdf("Synthetic Company", document, party)).split())
        for expected in ("Subtotal", "200.00", "Purchase tax (8.25%; source: " + SOURCE + ")", "16.50", "216.50"):
            self.assertIn(expected, text)
        self.assertNotIn("Sales tax", text)
        plain = {"id": "BILL-0002", "number": "BILL-0002", "kind": "AP", "posted_on": "2026-02-01",
                 "total": "50.00", "balance": "50.00"}
        plain_text = " ".join(text_of(document_pdf.invoice_pdf("Synthetic Company", plain, party)).split())
        self.assertNotIn("Subtotal", plain_text)
        self.assertNotIn("Purchase tax", plain_text)

    def test_sales_tax_invoice_still_works_and_keeps_purchase_tax_blank(self):
        rate = sales_tax_store.save_rate(self.store, {"name": "Synthetic City", "rate_percent": "5",
                                                      "payable_account_id": TAX_ACCOUNT,
                                                      "source_note": "Synthetic test rate"})
        doc_id = party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01",
                                            tax_rate_id=rate["rate_id"])
        row = self._rows()[doc_id]
        self.assertEqual((row["tax_amount"], row["total"], row["purchase_tax_amount"]),
                         ("5.00", "105.00", "0.00"))
        with self.assertRaises(RecordError):
            party_book.create_document(self.store, "AR", self.customer, "100.00", "2026-02-01",
                                       tax_rate_id=rate["rate_id"], purchase_tax_percent="5")


if __name__ == "__main__":
    unittest.main()
