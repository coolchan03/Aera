"""Document attachments: evidence stored in the company file, never the ledger."""
from datetime import date
from fractions import Fraction
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from aera.assets import Asset
from aera.documents import DOCUMENT_KINDS, DocumentLibrary, base_name
from aera.storage import CompanyStore
from ledger_fixture import Book

COMPANY = "22222222-2222-4222-8222-222222222222"
META = {"company_id": COMPANY, "name": "Synthetic documents", "currency": "USD", "fraction": 100}
PDF = b"%PDF-1.7 synthetic receipt"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _runtime():
    root = Path(__file__).resolve().parents[1] / ".runtime"
    root.mkdir(exist_ok=True)
    return root


def _xlsx():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
    return buffer.getvalue()


class DocumentLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="documents-", dir=_runtime())
        self.addCleanup(self.tmp.cleanup)
        self.store = CompanyStore.create(Path(self.tmp.name) / "docs.aera", META, b"opaque native fixture")
        self.library = DocumentLibrary(self.store)

    def attach(self, content=PDF, filename="receipt.pdf", kind="receipt", entity_type="transaction",
               entity_id="t1", **extra):
        return self.library.attach(content, filename=filename, kind=kind, entity_type=entity_type,
                                   entity_id=entity_id, actor="tester", **extra)

    def test_every_kind_has_a_label(self):
        self.assertEqual(len(DOCUMENT_KINDS), 15)
        self.assertTrue(all(label.strip() for label in DOCUMENT_KINDS.values()))

    def test_attach_list_and_read_round_trip(self):
        document = self.attach(note="Hardware store")
        self.assertEqual((document.filename, document.kind, document.media_type, document.size),
                         ("receipt.pdf", "receipt", "application/pdf", len(PDF)))
        self.assertEqual((document.entity_type, document.entity_id, document.note),
                         ("transaction", "t1", "Hardware store"))
        self.assertEqual(len(document.sha256), 64)
        self.assertEqual(self.library.documents_for("transaction", "t1"), [document])
        self.assertEqual(self.library.documents_of_kind("receipt"), [document])
        self.assertEqual(self.library.documents_of_kind("invoice"), [])
        self.assertEqual(self.library.read(document.attachment_id), PDF)
        self.assertEqual(document.as_dict()["linked_to"], {"entity_type": "transaction", "entity_id": "t1"})
        self.assertEqual(document.as_dict()["kind_label"], "Receipt")

    def test_media_types_from_suffix_and_explicit(self):
        self.assertEqual(self.attach(PNG, "scan.PNG").media_type, "image/png")
        self.assertEqual(self.attach(b"date,amount\n2026-01-01,5.00\n", "bank.csv",
                                     kind="bank_statement").media_type, "text/csv")
        sheet = self.attach(_xlsx(), "loan.xlsx", kind="loan_statement", entity_type="loan", entity_id="l1")
        self.assertTrue(sheet.media_type.endswith("spreadsheetml.sheet"))
        heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 8
        self.assertEqual(self.attach(heic, "photo", media_type="image/heic").media_type, "image/heic")

    def test_same_bytes_twice_is_one_attachment_with_two_links(self):
        first = self.attach(entity_id="t1")
        second = self.attach(filename="copy.pdf", entity_id="t2")
        self.assertEqual(first.attachment_id, second.attachment_id)
        self.assertNotEqual(first.link_id, second.link_id)
        self.assertEqual(len(self.store.attachment_links(attachment_id=first.attachment_id)), 2)
        self.assertEqual(second.filename, "copy.pdf")  # stored once; the link keeps its own name
        self.assertEqual(self.store.get_attachment(first.attachment_id)["filename"], "receipt.pdf")

    def test_kind_and_name_belong_to_the_link_not_the_stored_file(self):
        first = self.attach(filename="scan.pdf", kind="other")
        second = self.attach(filename="receipt.pdf", kind="receipt")
        self.assertEqual(first.attachment_id, second.attachment_id)
        self.assertNotEqual(first.link_id, second.link_id)
        self.assertEqual((second.kind, second.filename), ("receipt", "receipt.pdf"))
        self.assertEqual((first.kind, first.filename), ("other", "scan.pdf"))
        kinds = sorted(d.kind for d in self.library.documents_for("transaction", "t1"))
        self.assertEqual(kinds, ["other", "receipt"])
        self.assertEqual([d.link_id for d in self.library.documents_of_kind("receipt")], [second.link_id])
        # Attaching again with the same kind returns the existing active link.
        self.assertEqual(self.attach(filename="receipt.pdf", kind="receipt").link_id, second.link_id)

    def test_path_is_stripped_from_file_name(self):
        document = self.attach(b"plain text", "../../etc/passwd", kind="other", media_type="text/plain")
        self.assertEqual(document.filename, "passwd")
        self.assertEqual(base_name("C:\\Users\\me\\Scans\\receipt.pdf"), "receipt.pdf")
        for bad in ("", "folder/", "../..", "  /  "):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                self.attach(filename=bad)

    def test_contents_must_match_the_file_type(self):
        for content, name in ((b"MZ not a pdf", "receipt.pdf"), (PDF, "receipt.png"),
                              (PNG, "receipt.jpg"), (b"PK\x03\x04junk", "sheet.xlsx"),
                              (PDF, "notes.txt"), (b"\xff\xfe\x00bad", "data.csv")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.attach(content, name)
        with self.assertRaises(ValueError):
            self.attach(PDF, "receipt.pdf", media_type="image/png")
        with self.assertRaises(ValueError):
            self.attach(b"anything", "archive.zip")
        self.assertEqual(self.store.attachment_links(), [])

    def test_empty_unknown_kind_and_unknown_entity_are_refused(self):
        with self.assertRaises(ValueError):
            self.attach(b"")
        with self.assertRaises(ValueError):
            self.attach(kind="napkin")
        with self.assertRaises(ValueError):
            self.attach(entity_type="customer")
        with self.assertRaises(ValueError):
            self.attach(entity_id="bad id")
        self.assertEqual(self.store.attachment_links(), [])

    def test_detach_keeps_the_file_and_history(self):
        document = self.attach()
        self.library.detach(document.link_id, "tester")
        self.assertEqual(self.library.documents_for("transaction", "t1"), [])
        self.assertEqual(self.library.read(document.attachment_id), PDF)
        history = self.store.attachment_links(entity_type="transaction", entity_id="t1", include_removed=True)
        self.assertEqual(len(history), 1)
        self.assertIsNotNone(history[0]["removed_at"])
        with self.assertRaises(ValueError):
            self.library.detach(document.link_id, "tester")
        with self.assertRaises(ValueError):
            self.library.read("no-such-document")

    def test_attaching_never_changes_the_ledger(self):
        before = self.store.read()
        self.attach()
        after = self.store.read()
        self.assertEqual((before.generation, before.payload_hash), (after.generation, after.payload_hash))


class MissingDocumentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="documents-", dir=_runtime())
        self.addCleanup(self.tmp.cleanup)
        self.store = CompanyStore.create(Path(self.tmp.name) / "docs.aera", META, b"opaque native fixture")
        self.library = DocumentLibrary(self.store)
        book = Book()
        self.book = book
        book.post("2026-01-02", "Owner money", ("1010", 5_000_000), ("3300", -5_000_000))
        self.small = book.post("2026-02-01", "Coffee", ("6100", 7_499), ("1010", -7_499))["id"]
        self.at_limit = book.post("2026-02-02", "Printer ink", ("6200", 7_500), ("1010", -7_500))["id"]
        self.truck = book.post("2026-03-01", "Truck", ("1530", 3_000_000), ("1010", -3_000_000))["id"]
        book.post("2026-03-02", "Truck loan", ("1010", 2_000_000), ("2200", -2_000_000))
        self.ledger = book.view()
        self.truck_account = book.by_code["1530"]
        self.loan_account = book.by_code["2200"]

    def codes(self, **options):
        return [(s["code"], s["entity"]["entity_id"]) for s in self.library.missing_documents(self.ledger,
                                                                                             **options)]

    def test_suggestions_for_receipts_assets_and_loan_terms(self):
        found = self.codes()
        self.assertIn(("receipt_missing", self.at_limit), found)
        self.assertIn(("receipt_missing", self.truck), found)
        self.assertNotIn(("receipt_missing", self.small), found)
        self.assertIn(("asset_purchase_document_missing", self.truck_account), found)
        self.assertIn(("loan_terms_missing", self.loan_account), found)
        # Unused template accounts and owner money are not flagged.
        self.assertEqual(len(found), 4)
        suggestion = self.library.missing_documents(self.ledger)[0]
        self.assertLessEqual({"code", "entity", "message"}, set(suggestion))

    def test_threshold_is_configurable(self):
        self.assertIn(("receipt_missing", self.small), self.codes(receipt_threshold="10.00"))
        self.assertNotIn(("receipt_missing", self.at_limit), self.codes(receipt_threshold=Fraction(100)))

    def test_linked_documents_clear_suggestions(self):
        lib = self.library
        lib.attach(PDF, filename="ink.pdf", kind="receipt", entity_type="transaction",
                   entity_id=self.at_limit, actor="t")
        lib.attach(b"%PDF-bill of sale", filename="truck.pdf", kind="vehicle_purchase",
                   entity_type="transaction", entity_id=self.truck, actor="t")
        lib.attach(b"%PDF-loan terms", filename="terms.pdf", kind="loan_terms", entity_type="account",
                   entity_id=self.loan_account, actor="t")
        self.assertEqual(self.codes(), [])

    def test_reattached_bytes_count_as_the_new_kind(self):
        lib = self.library
        lib.attach(PDF, filename="scan.pdf", kind="other", entity_type="transaction",
                   entity_id=self.at_limit, actor="t")
        self.assertIn(("receipt_missing", self.at_limit), self.codes())
        second = lib.attach(PDF, filename="ink.pdf", kind="receipt", entity_type="transaction",
                            entity_id=self.at_limit, actor="t")
        self.assertEqual(second.kind, "receipt")
        self.assertNotIn(("receipt_missing", self.at_limit), self.codes())

    def test_document_on_register_asset_clears_asset_suggestion(self):
        buildings = self.book.by_code["1520"]
        self.book.post("2026-04-01", "Shop building", ("1520", 9_000_000), ("1010", -9_000_000))
        self.ledger = self.book.view()
        self.assertIn(("asset_purchase_document_missing", buildings), self.codes())
        self.library.attach(b"%PDF-closing statement", filename="closing.pdf", kind="closing_statement",
                            entity_type="asset", entity_id="lot1-building", actor="t")
        # Without the register the asset link cannot be tied to the account.
        self.assertIn(("asset_purchase_document_missing", buildings), self.codes())
        register = [Asset("lot1-building", "Shop building", "building", date(2026, 4, 1),
                          "90000.00", account_id=buildings),
                    Asset("lot1-land", "Shop land", "land", date(2026, 4, 1), "10000.00",
                          account_id=self.book.by_code["1510"])]
        found = self.codes(assets=register)
        self.assertNotIn(("asset_purchase_document_missing", buildings), found)
        self.assertIn(("asset_purchase_document_missing", self.truck_account), found)

    def test_bank_statement_is_not_a_receipt(self):
        self.library.attach(b"date,amount\n", filename="feb.csv", kind="bank_statement",
                            entity_type="transaction", entity_id=self.at_limit, actor="t")
        self.assertIn(("receipt_missing", self.at_limit), self.codes())

    def test_loan_named_liability_without_role_is_found(self):
        book = Book()
        mortgage = {"id": "f" * 32, "name": "Mortgage on shop", "code": "2300", "type": "LIABILITY",
                    "parent_id": book.by_code["2000"], "placeholder": False}
        book.accounts.append(mortgage)
        book.by_code["2300"] = mortgage["id"]
        book.post("2026-01-05", "Mortgage proceeds", ("1010", 10_000_000), ("2300", -10_000_000))
        found = [(s["code"], s["entity"]["entity_id"]) for s in self.library.missing_documents(book.view())]
        self.assertEqual(found, [("loan_terms_missing", mortgage["id"])])

    def test_date_range_limits_transactions(self):
        found = self.codes(start=date(2026, 3, 1))
        self.assertNotIn(("receipt_missing", self.at_limit), found)
        self.assertIn(("receipt_missing", self.truck), found)


if __name__ == "__main__":
    unittest.main()
