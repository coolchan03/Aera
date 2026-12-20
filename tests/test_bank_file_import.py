"""Bank statement file import (OFX, QIF, CSV, Excel, clipboard text, PDF) into saved bank lines. Synthetic fixtures only."""
import io
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import bank_file_import
from aera.bank_file_import import BankFileError
from aera.bank_lines import empty_book
from aera.bank_review import read_book, sync_into_company
from aera.company import CompanyService
from aera.company_records import load_state
from aera.feeds import Consent, Credential, FeedTransaction
from aera.imports import ColumnMapping
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "bank_import"
BANK = DemoEngine.BANK
MAPPING = ColumnMapping("bank-file", {"date": "Date", "payee": "Payee", "amount": "Amount"})


def fixture(name):
    return (FIXTURES / name).read_bytes()


def xlsx_bytes(rows):
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def pdf_bytes(lines):
    from reportlab.pdfgen import canvas
    stream = io.BytesIO()
    page = canvas.Canvas(stream)
    y = 750
    for line in lines:
        page.drawString(72, y, line)
        y -= 18
    page.save()
    return stream.getvalue()


class BankFileImportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic File Import")
        self.store = CompanyStore(self.path)

    def _import(self, data, fmt, mapping=None):
        return bank_file_import.import_bank_file(self.store, data=data, fmt=fmt, bank_account_id=BANK,
                                                 granted_by="owner", mapping=mapping)

    def test_ofx_sample_imports_two_lines_with_bank_ids(self):
        counts = self._import(fixture("sample.ofx"), "ofx")
        self.assertEqual((counts["added"], counts["duplicates"]), (2, 0))
        book = read_book(self.store)
        self.assertEqual([line.provider_id for line in book.lines], ["ofx:SYNTH0001", "ofx:SYNTH0002"])
        self.assertEqual(book.lines[0].amount, D("-12.50"))
        self.assertEqual(book.lines[0].date, "2026-01-05")

    def test_qif_sample_imports_two_lines(self):
        counts = self._import(fixture("sample.qif"), "qif")
        self.assertEqual(counts["added"], 2)
        book = read_book(self.store)
        self.assertEqual(book.lines[1].description, "Synthetic Client")
        self.assertEqual(book.lines[1].amount, D("250.00"))
        self.assertTrue(book.lines[0].provider_id.startswith("qif:"))

    def test_csv_sample_with_mapping_imports_two_lines(self):
        counts = self._import(fixture("sample.csv"), "csv", MAPPING)
        self.assertEqual(counts["added"], 2)
        book = read_book(self.store)
        self.assertEqual([line.description for line in book.lines], ["Synthetic Cafe", "Synthetic Client"])
        self.assertTrue(all(line.provider_id.startswith("csv:") for line in book.lines))

    def test_importing_the_same_file_twice_adds_nothing(self):
        for fmt, mapping, name in (("ofx", None, "sample.ofx"), ("qif", None, "sample.qif"),
                                   ("csv", MAPPING, "sample.csv")):
            with self.subTest(fmt=fmt):
                data = fixture(name)
                self._import(data, fmt, mapping)
                before = read_book(self.store).digest()
                counts = self._import(data, fmt, mapping)
                self.assertEqual((counts["added"], counts["duplicates"], counts["changed_needs_review"]),
                                 (0, 2, 0))
                self.assertEqual(read_book(self.store).digest(), before)
                self.setUp()

    def test_changed_ofx_line_under_known_id_is_counted_not_applied(self):
        self._import(fixture("sample.ofx"), "ofx")
        changed = fixture("sample.ofx").replace(b"-12.50", b"-99.00")
        counts = self._import(changed, "ofx")
        self.assertEqual((counts["added"], counts["changed_needs_review"]), (0, 1))
        self.assertEqual(read_book(self.store).line("ofx:SYNTH0001").amount, D("-12.50"))

    def test_malformed_csv_row_refuses_whole_file_with_line_numbers(self):
        with self.assertRaises(BankFileError) as raised:
            self._import(fixture("malformed.csv"), "csv", MAPPING)
        message = str(raised.exception)
        self.assertIn("line 3", message)
        self.assertIn("2026-13-40", message)
        self.assertIn("line 4", message)
        self.assertIn("Nothing was imported", message)
        self.assertIsNone(read_book(self.store))

    def test_csv_without_mapping_is_refused(self):
        with self.assertRaises(BankFileError):
            self._import(fixture("sample.csv"), "csv", None)
        self.assertIsNone(read_book(self.store))

    def test_mapping_missing_amount_is_refused(self):
        partial = ColumnMapping("bank-file", {"date": "Date", "payee": "Payee"})
        with self.assertRaises(BankFileError):
            self._import(fixture("sample.csv"), "csv", partial)

    def test_mapping_to_absent_column_is_refused(self):
        wrong = ColumnMapping("bank-file", {"date": "Posted", "amount": "Amount"})
        with self.assertRaises(BankFileError):
            self._import(fixture("sample.csv"), "csv", wrong)

    def test_identical_csv_rows_in_one_file_keep_distinct_ids(self):
        data = b"Date,Payee,Amount\n2026-01-05,Synthetic Cafe,-3.00\n2026-01-05,Synthetic Cafe,-3.00\n"
        counts = self._import(data, "csv", MAPPING)
        self.assertEqual(counts["added"], 2)

    def test_ofx_repeated_fitid_is_refused(self):
        data = fixture("sample.ofx").replace(b"SYNTH0002", b"SYNTH0001")
        with self.assertRaises(BankFileError):
            self._import(data, "ofx")
        self.assertIsNone(read_book(self.store))

    def test_saved_mapping_round_trips_per_bank_account(self):
        self.assertIsNone(bank_file_import.saved_mapping(self.store, BANK))
        bank_file_import.save_mapping(self.store, BANK, MAPPING)
        self.assertEqual(bank_file_import.saved_mapping(self.store, BANK), MAPPING)
        self.assertIsNone(bank_file_import.saved_mapping(self.store, "f" * 32))

    def test_unsupported_detected_format_is_refused(self):
        iif = b"!TRNS\tDATE\tACCNT\n!ENDTRNS\nTRNS\t1/1/2026\tBank\nENDTRNS\n"
        with self.assertRaises(BankFileError) as raised:
            bank_file_import.resolve_format(iif, "transactions.iif")
        self.assertIn("cannot be imported", str(raised.exception))

    def test_pdf_content_is_recognized_as_pdf(self):
        self.assertEqual(bank_file_import.resolve_format(b"%PDF-1.4 synthetic", "statement.pdf"), "pdf")

    def test_xlsx_with_mapping_imports_two_lines_and_reimport_adds_nothing(self):
        from datetime import date
        data = xlsx_bytes([["Date", "Payee", "Amount"],
                           [date(2026, 1, 5), "Synthetic Cafe", -12.5],
                           [date(2026, 1, 6), "Synthetic Client", 250]])
        self.assertEqual(bank_file_import.resolve_format(data, "statement.xlsx"), "xlsx")
        counts = self._import(data, "xlsx", MAPPING)
        self.assertEqual(counts["added"], 2)
        book = read_book(self.store)
        self.assertEqual([line.description for line in book.lines], ["Synthetic Cafe", "Synthetic Client"])
        self.assertEqual([line.amount for line in book.lines], [D("-12.5"), D("250")])
        self.assertTrue(all(line.provider_id.startswith("xlsx:") for line in book.lines))
        counts = self._import(data, "xlsx", MAPPING)
        self.assertEqual((counts["added"], counts["duplicates"]), (0, 2))

    def test_xlsx_bad_row_refuses_the_whole_file(self):
        data = xlsx_bytes([["Date", "Payee", "Amount"],
                           ["2026-01-05", "Synthetic Cafe", "-12.50"],
                           ["2026-13-40", "Synthetic Bad", "-1.00"]])
        with self.assertRaises(BankFileError) as raised:
            self._import(data, "xlsx", MAPPING)
        self.assertIn("line 3", str(raised.exception))
        self.assertIsNone(read_book(self.store))

    def test_xlsx_without_mapping_is_refused(self):
        data = xlsx_bytes([["Date", "Payee", "Amount"],
                           ["2026-01-05", "Synthetic Cafe", "-12.50"]])
        with self.assertRaises(BankFileError):
            self._import(data, "xlsx", None)
        self.assertIsNone(read_book(self.store))

    def test_clipboard_tab_text_imports_and_reimport_adds_nothing(self):
        data = ("Date\tPayee\tAmount\n2026-01-05\tSynthetic Cafe\t-12.50\n"
                "2026-01-06\tSynthetic Client\t250.00\n").encode("utf-8")
        counts = self._import(data, "clipboard", MAPPING)
        self.assertEqual(counts["added"], 2)
        book = read_book(self.store)
        self.assertEqual([line.description for line in book.lines], ["Synthetic Cafe", "Synthetic Client"])
        self.assertTrue(all(line.provider_id.startswith("clipboard:") for line in book.lines))
        counts = self._import(data, "clipboard", MAPPING)
        self.assertEqual((counts["added"], counts["duplicates"]), (0, 2))

    def test_clipboard_comma_text_and_empty_paste_handling(self):
        data = b"Date,Payee,Amount\n2026-01-05,Synthetic Cafe,-12.50\n"
        counts = self._import(data, "clipboard", MAPPING)
        self.assertEqual(counts["added"], 1)
        with self.assertRaises(BankFileError):
            self._import(b"   \n", "clipboard", MAPPING)

    def test_pdf_text_statement_imports_and_reimport_adds_nothing(self):
        data = pdf_bytes(["Synthetic Bank Statement",
                          "2026-01-05 Synthetic Cafe -12.50",
                          "2026-01-06 Synthetic Client 250.00"])
        counts = self._import(data, "pdf")
        self.assertEqual(counts["added"], 2)
        book = read_book(self.store)
        self.assertEqual([line.amount for line in book.lines], [D("-12.50"), D("250.00")])
        self.assertEqual([line.description for line in book.lines], ["Synthetic Cafe", "Synthetic Client"])
        self.assertTrue(all(line.provider_id.startswith("pdf:") for line in book.lines))
        counts = self._import(data, "pdf")
        self.assertEqual((counts["added"], counts["duplicates"]), (0, 2))

    def test_pdf_without_text_is_refused(self):
        data = pdf_bytes([])
        with self.assertRaises(BankFileError) as raised:
            self._import(data, "pdf")
        self.assertIn("no text layer", str(raised.exception))
        self.assertIsNone(read_book(self.store))

    def test_inspect_file_shows_xlsx_preview(self):
        data = xlsx_bytes([["Date", "Payee", "Amount"],
                           ["2026-01-05", "Synthetic Cafe", "-12.50"]])
        preview = bank_file_import.inspect_file(data, "statement.xlsx", "xlsx")
        self.assertEqual(preview.format, "xlsx")
        self.assertEqual(preview.header, ("Date", "Payee", "Amount"))
        self.assertEqual(preview.row_count, 1)
        self.assertEqual(preview.sample[0], ("2026-01-05", "Synthetic Cafe", "-12.50"))

    def test_unknown_content_asks_for_format(self):
        self.assertIsNone(bank_file_import.resolve_format(b"plain words only", "notes.txt"))

    def test_sync_path_shares_known_ids_with_simplefin_style_sync(self):
        """A file line and a feed line with the same provider ID are one line, not two."""
        class Fixed:
            def fetch(self, credential, since):
                return [FeedTransaction("ofx:SYNTH0001", "2026-01-05", D("-12.50"), "Synthetic Cafe")]
        sync_into_company(self.store, adapter=Fixed(), credential=Credential("feed", "x"),
                          consent=Consent("feed", "owner", "read-transactions"), since="2026-01-01",
                          bank_account_id=BANK)
        counts = self._import(fixture("sample.ofx"), "ofx")
        self.assertEqual(counts["added"], 1)
        self.assertEqual(len(read_book(self.store).lines), 2)
        self.assertIn("feeds", load_state(self.store))


class PreviewTests(unittest.TestCase):
    def test_preview_shows_format_and_first_rows(self):
        preview = bank_file_import.inspect_file(fixture("sample.csv"), "sample.csv", "csv")
        self.assertEqual(preview.format, "csv")
        self.assertEqual(preview.header, ("Date", "Payee", "Amount"))
        self.assertEqual(preview.row_count, 2)
        self.assertEqual(preview.sample[0], ("2026-01-05", "Synthetic Cafe", "-12.50"))

    def test_guess_mapping_finds_common_column_names(self):
        guess = bank_file_import.guess_mapping(("Date", "Payee", "Amount"))
        self.assertEqual(guess, {"date": "Date", "amount": "Amount", "payee": "Payee"})


if __name__ == "__main__":
    unittest.main()
