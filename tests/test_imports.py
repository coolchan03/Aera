import unittest
import hashlib
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from aera.permissions import PermissionDenied, Role, UserPermissions
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from aera.imports import (ImportBatch, ImportDecision, ImportInbox, ImportRow, ImportStatus,
                          SQLiteImportBatchStore, SQLiteImportMappingStore)
from aera.report_exports import export_pdf
from aera.reports import ReportEngine, SourcePosting
from datetime import date
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5, uuid4

from aera.models import PostingCommand, SplitInput
from aera.storage import Receipt
from aera.models import AccountView, BookView
from aera.validation import validate_posting
from aera.provenance import content_hash


class ImportInboxTests(unittest.TestCase):
    def test_uncertain_layout_is_corrected_with_saved_mapping_after_restart(self):
        with TemporaryDirectory() as directory:
            batch_path = Path(directory) / "batches.sqlite"
            mapping_path = Path(directory) / "mappings.sqlite"
            content = b"POSTED,NET\n2026-12-01,-4.25\n"
            first = ImportInbox(batch_store=SQLiteImportBatchStore(batch_path),
                                mapping_store=SQLiteImportMappingStore(mapping_path))
            imported = first.import_content("statement.data", content)
            self.assertTrue(imported.recognition["review_required"])
            self.assertEqual(imported.recognition["confidence"], "content")
            first.save_mapping("bank-layout", {"date": "POSTED", "amount": "NET"})
            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(batch_path),
                                    mapping_store=SQLiteImportMappingStore(mapping_path))
            recovered = restarted.batches[0]
            mapped = restarted.apply_mapping(recovered.source.content_hash, "bank-layout")
            self.assertEqual(mapped.rows[0].values, {"date": "2026-12-01", "amount": "-4.25"})
            self.assertEqual(mapped.rows[0].row_number, recovered.rows[0].row_number)
            self.assertEqual(mapped.original_source_hash, recovered.source.content_hash)
            self.assertTrue(restarted.mappings[0]["fields"] ==
                            {"amount": "NET", "date": "POSTED"})

    def test_supported_format_source_hashes_and_locations_survive_restart(self):
        with TemporaryDirectory() as directory:
            store_path = Path(directory) / "imports.sqlite"
            store = SQLiteImportBatchStore(store_path)
            inbox = ImportInbox(batch_store=store)
            workbook = BytesIO()
            with ZipFile(workbook, "w", ZIP_DEFLATED) as archive:
                archive.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData><row><c r='A1' t='inlineStr'><is><t>date</t></is></c><c r='B1' t='inlineStr'><is><t>amount</t></is></c></row><row><c r='A2' t='inlineStr'><is><t>2026-12-01</t></is></c><c r='B2'><v>-4.25</v></c></row></sheetData></worksheet>")
            report = ReportEngine().build(
                (SourcePosting("cash", "ASSET", "4.25", date(2026, 12, 1),
                               "synthetic-source", "cash"),),
                basis="cash", generation=1, book_hash="a" * 64)
            pdf_content = export_pdf(report)
            sources = (
                ("bank.csv", b"date,amount\n2026-12-01,-4.25\n"),
                ("bank.qif", b"!Type:Bank\nD12/01/2026\nT-4.25\nPCoffee\n^"),
                ("bank.ofx", b"<OFX><BANKTRANLIST><STMTTRN><DTPOSTED>20261201</DTPOSTED>"
                 b"<TRNAMT>-4.25</TRNAMT><FITID>fit-1</FITID></STMTTRN></BANKTRANLIST></OFX>"),
                ("bank.iif", b"!TRNS\tDATE\tAMOUNT\nTRNS\t12/01/2026\t-4.25\n"),
                ("bank.xlsx", workbook.getvalue()),
                ("statement.pdf", pdf_content),
            )
            for name, content in sources:
                batch = (inbox.import_xlsx(name, content) if name.endswith(".xlsx") else
                         inbox.import_pdf(name, content) if name.endswith(".pdf") else
                         inbox.import_content(name, content))
                expected_hash = (content_hash(content.hex())
                                 if name.endswith((".xlsx", ".pdf")) else
                                 content_hash(content.decode("utf-8")))
                self.assertEqual(batch.source.content_hash, expected_hash, name)
                self.assertTrue(batch.rows)
                self.assertGreaterEqual(batch.rows[0].row_number, 1)
                if name.endswith(".pdf"):
                    self.assertEqual(batch.rows[0].values["page"], "1")
            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(store_path))
            self.assertEqual(len(restarted.batches), len(sources))
            for source, batch in zip(sources, restarted.batches):
                expected_hash = (content_hash(source[1].hex())
                                 if source[0].endswith((".xlsx", ".pdf")) else
                                 content_hash(source[1].decode("utf-8")))
                self.assertEqual(batch.source.content_hash, expected_hash, source[0])
                self.assertGreaterEqual(batch.rows[0].row_number, 1)
                if source[0].endswith(".pdf"):
                    self.assertEqual(batch.rows[0].values["page"], "1")

    def test_import_rows_expose_ambiguous_existing_transaction_matches(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
        existing = [
            {"id": "posted-1", "date": date(2026, 12, 8), "amount": "-7.25"},
            {"id": "posted-2", "date": date(2026, 12, 8), "amount": "-7.25"},
        ]

        results = inbox.match_candidates(batch.source.content_hash, existing)

        self.assertEqual(results[0]["status"], "manual_review")
        self.assertEqual(results[0]["candidate_ids"], ("posted-1", "posted-2"))
        self.assertEqual(results[0]["row_hash"], batch.rows[0].row_hash)

    def test_import_inbox_flags_near_date_same_amount_as_manual_review(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
        ledger = ({"id": "posted-next-day", "date": date(2026, 12, 9),
                   "amount": "-7.25"},)

        candidate = inbox.match_candidates(batch.source.content_hash, ledger)[0]

        self.assertEqual(candidate["status"], "manual_review")
        self.assertEqual(candidate["candidate_ids"], ("posted-next-day",))
        with self.assertRaises(ValueError):
            inbox.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                               ledger, "reviewer", review_id="near-match")
        selected = inbox.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                                      ledger, "reviewer", review_id="near-match",
                                      selected_id="posted-next-day")
        self.assertEqual(selected["selected_id"], "posted-next-day")

    def test_import_match_review_is_idempotent_and_retains_row_provenance(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
        records = ({"id": "posted-1", "date": date(2026, 12, 8), "amount": "-7.25"},)

        review = inbox.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                                    records, " reviewer ", review_id="match-1",
                                    selected_id=" posted-1 ")

        self.assertEqual(review["source_hash"], batch.source.content_hash)
        self.assertEqual(review["row_hash"], batch.rows[0].row_hash)
        self.assertEqual(review["selected_id"], "posted-1")
        self.assertEqual(inbox.match_reviews, (review,))
        self.assertEqual(inbox.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                                            records, "reviewer", review_id="match-1",
                                            selected_id="posted-1"), review)

    def test_import_match_review_rejects_ambiguous_or_competing_selection(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
        records = ({"id": "posted-1", "date": date(2026, 12, 8), "amount": "-7.25"},
                   {"id": "posted-2", "date": date(2026, 12, 8), "amount": "-7.25"})

        with self.assertRaises(ValueError):
            inbox.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                               records, "reviewer", review_id="match-1")
        inbox.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                           records, "reviewer", review_id="match-1", selected_id="posted-1")
        second = inbox.import_csv("bank2.csv",
                                  "date,amount\n2026-12-08,-7.25\n2026-12-09,-3.00\n")
        with self.assertRaises(ValueError):
            inbox.review_match(second.source.content_hash, second.rows[0].row_hash,
                               records, "reviewer", review_id="match-2", selected_id="posted-1")

    def test_statement_completeness_check_flags_unexplained_balance_difference(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")

        result = inbox.check_statement_completeness(
            batch.source.content_hash, beginning_balance="100.00", ending_balance="90.00")

        self.assertEqual(result["status"], "discrepancy")
        self.assertEqual(result["expected_change"], "-10.00")
        self.assertEqual(result["imported_change"], "-7.25")
        self.assertEqual(result["difference"], "2.75")
        self.assertEqual(result["row_hashes"], (batch.rows[0].row_hash,))

    def test_statement_source_account_period_and_tie_result_survive_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-batches.sqlite"
            inbox = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            activity = inbox.import_csv(
                "activity.csv",
                "date,amount\n2026-11-30,100.00\n2026-12-08,-7.25\n2026-12-20,-2.75\n")
            statement = inbox.import_csv("statement.csv", "period,balance\nDecember,90.00\n")

            check = inbox.check_statement_completeness(
                activity.source.content_hash, beginning_balance="100.00", ending_balance="90.00",
                statement_source_hash=statement.source.content_hash, account_id="cash-account",
                period_start=date(2026, 12, 1), period_end=date(2026, 12, 31))
            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(path))

            self.assertEqual(check["status"], "tied")
            self.assertEqual(check["row_hashes"], tuple(row.row_hash for row in activity.rows[1:]))
            self.assertEqual(restarted.statement_checks[0]["check_id"], check["check_id"])
            self.assertEqual(restarted.statement_checks[0]["statement_source_hash"],
                             statement.source.content_hash)
            with self.assertRaises(ValueError):
                restarted.check_statement_completeness(
                    activity.source.content_hash, beginning_balance="100.00", ending_balance="91.00",
                    statement_source_hash=statement.source.content_hash, account_id="cash-account",
                    period_start=date(2026, 12, 1), period_end=date(2026, 12, 31))

    def test_saved_column_mapping_survives_import_inbox_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-mappings.sqlite"
            first = ImportInbox(mapping_store=SQLiteImportMappingStore(path))
            first.save_mapping("bank-basic", {"date": "DATE", "amount": "AMT"})

            restarted = ImportInbox(mapping_store=SQLiteImportMappingStore(path))
            self.assertEqual(restarted.mappings[0]["name"], "bank-basic")
            self.assertEqual(restarted.mappings[0]["fields"], {"amount": "AMT", "date": "DATE"})
            source = restarted.import_csv("bank.csv", "DATE,AMT\n2026-12-08,-7.25\n")
            mapped = restarted.apply_mapping(source.source.content_hash, "bank-basic")

            self.assertEqual(mapped.rows[0].values, {"date": "2026-12-08", "amount": "-7.25"})
            self.assertEqual(mapped.original_source_hash, source.source.content_hash)

    def test_import_batch_and_review_decisions_survive_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-batches.sqlite"
            first = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            batch = first.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
            first.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                             ImportDecision.ACCEPT, "reviewer")

            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(path))

            self.assertEqual(restarted.batches[0].rows[0].values,
                             {"date": "2026-12-08", "amount": "-7.25"})
            self.assertEqual(restarted.review_summary(batch.source.content_hash)["accepted"], 1)
            self.assertEqual(restarted.approved_rows(batch.source.content_hash)[0].row_hash,
                             batch.rows[0].row_hash)
            duplicate = restarted.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
            self.assertEqual(duplicate.status, ImportStatus.DUPLICATE)

    def test_two_import_inboxes_atomically_classify_duplicate_and_conflicting_sources(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-batches.sqlite"
            first = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            second = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            third = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            original = first.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")

            duplicate = second.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
            conflict = third.import_csv("bank.csv", "date,amount\n2026-12-09,-3.00\n")

            self.assertEqual(original.status, ImportStatus.REVIEW)
            self.assertEqual(duplicate.status, ImportStatus.DUPLICATE)
            self.assertEqual(conflict.status, ImportStatus.CONFLICT)
            self.assertEqual(len(ImportInbox(batch_store=SQLiteImportBatchStore(path)).batches), 1)

    def test_durable_duplicate_qbo_import_keeps_original_source_type(self):
        content = "<OFX><BANKMSGSRSV1><STMTTRN><FITID>id1</FITID><DTPOSTED>20261208</DTPOSTED><TRNAMT>-7.25</TRNAMT></STMTTRN></BANKMSGSRSV1></OFX>"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-batches.sqlite"
            inbox = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            inbox.import_qbo("bank.qbo", content)
            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            duplicate = restarted.import_qbo("bank.qbo", content)
            self.assertEqual(restarted.batches[0].source.source_type, "qbo")
            self.assertEqual(duplicate.status, ImportStatus.DUPLICATE)

    def test_import_match_selection_survives_restart_and_remains_reserved(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-batches.sqlite"
            store = SQLiteImportBatchStore(path)
            inbox = ImportInbox(batch_store=store)
            batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
            records = ({"id": "posted-1", "date": date(2026, 12, 8), "amount": "-7.25"},)
            decision = inbox.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                                          records, "reviewer", review_id="match-1",
                                          selected_id="posted-1")

            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(path))

            self.assertEqual(restarted.match_reviews[0], decision)
            self.assertEqual(restarted.review_match(batch.source.content_hash, batch.rows[0].row_hash,
                                                    records, "reviewer", review_id="match-1",
                                                    selected_id="posted-1"), decision)
            second = restarted.import_csv("bank2.csv",
                                          "date,amount\n2026-12-08,-7.25\n2026-12-09,-3.00\n")
            with self.assertRaises(ValueError):
                restarted.review_match(second.source.content_hash, second.rows[0].row_hash,
                                       records, "reviewer", review_id="match-2",
                                       selected_id="posted-1")

    def test_import_posting_command_and_receipt_survive_restart(self):
        company_id = "12345678-1234-4234-8234-123456789abc"
        cash_id = "11111111-1111-4111-8111-111111111111"
        expense_id = "22222222-2222-4222-8222-222222222222"

        class Service:
            generation = 0
            receipts = {}

            def inspect(self, _path, **_kwargs):
                return SimpleNamespace(generation=self.generation,
                                       metadata={"company_id": company_id}), None

            def validate(self, _path, command, **_kwargs):
                book = BookView(company_id, "USD", 100, (
                    AccountView(cash_id, company_id, "USD", 100, "ASSET"),
                    AccountView(expense_id, company_id, "USD", 100, "EXPENSE")))
                return validate_posting(command, book)

            def post(self, _path, command, *, expected_generation, **_kwargs):
                if command.command_id in self.receipts:
                    return self.receipts[command.command_id]
                if expected_generation != self.generation:
                    raise ValueError("stale generation")
                self.generation += 1
                receipt = Receipt(command.command_id, self.generation, "a" * 64, str(uuid4()))
                self.receipts[command.command_id] = receipt
                return receipt

        def build_command(row, command_id):
            amount = row.values["amount"]
            return PostingCommand(command_id, company_id, row.values["date"], "USD", "Imported",
                                  (SplitInput(cash_id, amount),
                                   SplitInput(expense_id, format(-Decimal(amount), "f"))))

        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-batches.sqlite"
            service = Service()
            inbox = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-08,-7.25\n")
            inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                             ImportDecision.ACCEPT, "reviewer")
            original = inbox.post_approved(batch.source.content_hash, service, "company.aera",
                                           command_builder=build_command, actor="poster")

            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(path))

            self.assertEqual(restarted.posting_receipts[0]["receipt"], original[0])
            self.assertEqual(restarted.post_approved(batch.source.content_hash, service, "company.aera",
                                                     command_builder=build_command, actor="poster"), original)
            self.assertEqual(service.generation, 1)

    def test_reviewed_import_rows_post_through_company_boundary_with_retry_identity(self):
        company_id = "12345678-1234-4234-8234-123456789abc"
        cash_id = "11111111-1111-4111-8111-111111111111"
        expense_id = "22222222-2222-4222-8222-222222222222"

        class FakeCompanyService:
            def __init__(self):
                self.generation = 0
                self.receipts = {}
                self.commands = {}
                self.fail_reversal = False
                self.reversal_calls = 0

            def inspect(self, path, **kwargs):
                return SimpleNamespace(generation=self.generation,
                                       metadata={"company_id": company_id}), None

            def validate(self, path, command, **kwargs):
                book = BookView(company_id, "USD", 100, (
                    AccountView(cash_id, company_id, "USD", 100, "ASSET"),
                    AccountView(expense_id, company_id, "USD", 100, "EXPENSE")))
                return validate_posting(command, book)

            def post(self, path, command, *, expected_generation, actor, approved, **kwargs):
                if command.command_id in self.receipts:
                    return self.receipts[command.command_id]
                if command.description.startswith("Import reversal"):
                    self.reversal_calls += 1
                    if self.fail_reversal and self.reversal_calls == 2:
                        self.fail_reversal = False
                        raise RuntimeError("temporary reversal failure")
                if expected_generation != self.generation or approved is not True:
                    raise ValueError("stale or unapproved")
                self.generation += 1
                receipt = Receipt(command.command_id, self.generation, "a" * 64, str(uuid4()))
                self.receipts[command.command_id] = receipt
                self.commands[command.command_id] = command
                return receipt

        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        store_path = Path(temporary.name) / "import-batches.sqlite"
        inbox = ImportInbox(batch_store=SQLiteImportBatchStore(store_path))
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n2026-12-02,-5.75\n")
        for row in batch.rows:
            inbox.review_row(batch.source.content_hash, row.row_hash, ImportDecision.ACCEPT, "reviewer")
        service = FakeCompanyService()

        def build_command(row, command_id):
            amount = row.values["amount"]
            return PostingCommand(command_id, company_id, row.values["date"], "USD",
                                  "Imported bank transaction",
                                  (SplitInput(cash_id, amount), SplitInput(expense_id,
                                   format(-Decimal(amount), "f"))))

        first = inbox.post_approved(batch.source.content_hash, service, "company.aera",
                                    command_builder=build_command, actor="poster")
        retry = inbox.post_approved(batch.source.content_hash, service, "company.aera",
                                    command_builder=build_command, actor="poster")
        self.assertEqual(len(first), 2)
        self.assertIs(first[0], retry[0])
        self.assertEqual(service.generation, 2)
        self.assertEqual(len(inbox.posting_receipts), 2)
        service.fail_reversal = True
        with self.assertRaises(RuntimeError):
            inbox.reverse_posted_batch(
                batch.source.content_hash, "reversal-1", service, "company.aera",
                reversal_date=date(2026, 12, 31), actor="poster")
        self.assertEqual(len(inbox.reversal_receipts), 1)
        inbox = ImportInbox(batch_store=SQLiteImportBatchStore(store_path))
        self.assertEqual(len(inbox.reversal_receipts), 1)
        with self.assertRaises(ValueError):
            inbox.reverse_posted_batch(
                batch.source.content_hash, "reversal-2", service, "company.aera",
                reversal_date=date(2026, 12, 31), actor="poster")
        reversal_receipts = inbox.reverse_posted_batch(
            batch.source.content_hash, "reversal-1", service, "company.aera",
            reversal_date=date(2026, 12, 31), actor="poster")
        self.assertEqual(len(reversal_receipts), 2)
        self.assertEqual(service.generation, 4)
        self.assertEqual(len(inbox.reversal_receipts), 2)
        for original_receipt, reversal_receipt in zip(first, reversal_receipts):
            original_command = service.commands[original_receipt.command_id]
            reversal_command = service.commands[reversal_receipt.command_id]
            self.assertEqual(tuple(split.account_id for split in original_command.splits),
                             tuple(split.account_id for split in reversal_command.splits))
            self.assertEqual(tuple(Decimal(split.value) for split in original_command.splits),
                             tuple(-Decimal(split.value) for split in reversal_command.splits))
        self.assertEqual(inbox.reverse_posted_batch(
            batch.source.content_hash, "reversal-1", service, "company.aera",
            reversal_date=date(2026, 12, 31), actor="poster"),
            reversal_receipts)
        with self.assertRaises(ValueError):
            inbox.post_approved(batch.source.content_hash, service, "company.aera",
                                command_builder=build_command, actor="poster")

    def test_import_batch_requires_every_row_reviewed_before_any_post(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n2026-12-02,-5.75\n")
        inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                         ImportDecision.ACCEPT, "reviewer")
        with self.assertRaises(ValueError):
            inbox.post_approved(batch.source.content_hash, object(), "company.aera",
                                command_builder=lambda row, command_id: None, actor="poster")

    def test_import_posting_can_resume_after_partial_commit_without_duplicate_rows(self):
        company_id = "12345678-1234-4234-8234-123456789abc"
        cash_id = "11111111-1111-4111-8111-111111111111"
        expense_id = "22222222-2222-4222-8222-222222222222"

        class FailSecondPostOnce:
            def __init__(self):
                self.generation = 0
                self.receipts = {}
                self.fail = True
                self.calls = 0

            def inspect(self, path, **kwargs):
                return SimpleNamespace(generation=self.generation,
                                       metadata={"company_id": company_id}), None

            def validate(self, path, command, **kwargs):
                book = BookView(company_id, "USD", 100, (
                    AccountView(cash_id, company_id, "USD", 100, "ASSET"),
                    AccountView(expense_id, company_id, "USD", 100, "EXPENSE")))
                return validate_posting(command, book)

            def post(self, path, command, *, expected_generation, actor, approved, **kwargs):
                if command.command_id in self.receipts:
                    return self.receipts[command.command_id]
                self.calls += 1
                if self.calls == 2 and self.fail:
                    self.fail = False
                    raise RuntimeError("temporary native failure")
                self.generation += 1
                receipt = Receipt(command.command_id, self.generation, "b" * 64, str(uuid4()))
                self.receipts[command.command_id] = receipt
                return receipt

        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n2026-12-02,-5.75\n")
        for row in batch.rows:
            inbox.review_row(batch.source.content_hash, row.row_hash, ImportDecision.ACCEPT, "reviewer")
        service = FailSecondPostOnce()

        def build_command(row, command_id):
            amount = Decimal(row.values["amount"])
            return PostingCommand(command_id, company_id, row.values["date"], "USD", "Imported",
                                  (SplitInput(cash_id, format(amount, "f")),
                                   SplitInput(expense_id, format(-amount, "f"))))

        with self.assertRaises(RuntimeError):
            inbox.post_approved(batch.source.content_hash, service, "company.aera",
                                command_builder=build_command, actor="poster")
        self.assertEqual(len(inbox.posting_receipts), 1)
        receipts = inbox.post_approved(batch.source.content_hash, service, "company.aera",
                                       command_builder=build_command, actor="poster")
        self.assertEqual(len(receipts), 2)
        self.assertEqual(service.generation, 2)

    def test_direct_import_records_freeze_nested_state(self):
        values = {"amount": "4.25", "metadata": {"tags": ["original"]}}
        row = ImportRow(2, values, "a" * 64)
        batch = ImportBatch("source", [row], ImportStatus.REVIEW)
        values["amount"] = "999"
        values["metadata"]["tags"].append("mutated")
        self.assertEqual(row.values["amount"], "4.25")
        self.assertEqual(row.values["metadata"]["tags"], ("original",))
        self.assertEqual(batch.rows, (row,))
        with self.assertRaises(TypeError):
            row.values["amount"] = "999"
        with self.assertRaises(TypeError):
            row.values["metadata"]["tags"] = ()
    def test_csv_import_retains_rows_and_source_hash(self):
        inbox = ImportInbox()
        batch = inbox.import_csv(
            "bank.csv", "date,description,amount\n2026-12-01,Coffee,-4.25\n"
        )
        self.assertEqual(batch.status, ImportStatus.REVIEW)
        self.assertEqual(len(batch.rows), 1)
        self.assertEqual(batch.rows[0].values["description"], "Coffee")
        self.assertEqual(len(batch.source.content_hash), 64)

    def test_clipboard_import_is_review_only_and_provenance_distinct(self):
        batch = ImportInbox().import_clipboard(
            "clipboard-2026-12-07", "date,description,amount\n2026-12-01,Coffee,-4.25\n")
        self.assertEqual(batch.status, ImportStatus.REVIEW)
        self.assertEqual(batch.source.source_type, "clipboard")
        self.assertEqual(batch.rows[0].values["description"], "Coffee")

    def test_duplicate_source_is_not_imported_twice(self):
        inbox = ImportInbox()
        first = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n")
        second = inbox.import_csv("renamed.csv", "date,amount\n2026-12-01,4\n")
        self.assertEqual(second.status, ImportStatus.DUPLICATE)
        self.assertEqual(second.source.content_hash, first.source.content_hash)
        conflict = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,5\n")
        self.assertEqual(conflict.status, ImportStatus.CONFLICT)
        with self.assertRaises(ValueError):
            inbox.approved_export(conflict.source.content_hash)

    def test_changed_content_for_same_source_is_flagged_as_conflict(self):
        inbox = ImportInbox()
        inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n")
        conflict = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,5\n")
        self.assertEqual(conflict.status, ImportStatus.CONFLICT)
        self.assertEqual(conflict.rows, ())

    def test_malformed_csv_is_rejected_without_batch(self):
        inbox = ImportInbox()
        with self.assertRaises(ValueError):
            inbox.import_csv("bank.csv", "date,amount\n2026-12-01\n")
        self.assertEqual(inbox.batches, ())

    def test_row_review_requires_actor_and_records_explicit_decision(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n")
        decision = inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                                    ImportDecision.ACCEPT, "reviewer")
        self.assertEqual(decision.action, ImportDecision.ACCEPT)
        self.assertEqual(decision.actor, "reviewer")
        with self.assertRaises(ValueError):
            inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                             ImportDecision.REJECT, " ")
        with self.assertRaises(ValueError):
            inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                             ImportDecision.REJECT, "reviewer-2")

    def test_review_summary_proves_batch_is_decided(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n2026-12-02,5\n")
        inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                         ImportDecision.ACCEPT, "reviewer")
        summary = inbox.review_summary(batch.source.content_hash)
        self.assertEqual((summary["accepted"], summary["rejected"], summary["pending"]), (1, 0, 1))
        self.assertFalse(summary["complete"])
        self.assertIsInstance(summary, MappingProxyType)
        with self.assertRaises(TypeError):
            summary["accepted"] = 99
        inbox.review_row(batch.source.content_hash, batch.rows[1].row_hash,
                         ImportDecision.REJECT, "reviewer")
        self.assertTrue(inbox.review_summary(batch.source.content_hash)["complete"])
        self.assertEqual(inbox.approved_rows(batch.source.content_hash), (batch.rows[0],))

    def test_identical_rows_have_distinct_review_identity(self):
        inbox = ImportInbox()
        batch = inbox.import_csv(
            "bank.csv", "date,amount\n2026-12-01,4\n2026-12-01,4\n")
        self.assertNotEqual(batch.rows[0].row_hash, batch.rows[1].row_hash)
        for row in batch.rows:
            inbox.review_row(batch.source.content_hash, row.row_hash,
                             ImportDecision.ACCEPT, "reviewer")
        self.assertTrue(inbox.review_summary(batch.source.content_hash)["complete"])
        self.assertEqual(len(inbox.approved_rows(batch.source.content_hash)), 2)

    def test_approved_rows_requires_complete_review(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n")
        with self.assertRaises(ValueError):
            inbox.approved_rows(batch.source.content_hash)

    def test_approved_export_retains_source_rows_and_reviewers(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n")
        inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                         ImportDecision.ACCEPT, " reviewer ")
        exported = inbox.approved_export(batch.source.content_hash)
        self.assertEqual(exported["source"]["content_hash"], batch.source.content_hash)
        self.assertEqual(exported["rows"][0]["row_hash"], batch.rows[0].row_hash)
        self.assertEqual(exported["rows"][0]["reviewer"], "reviewer")

    def test_approved_export_is_immutable_at_every_handoff_level(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,4\n")
        inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                         ImportDecision.ACCEPT, "reviewer")

        exported = inbox.approved_export(batch.source.content_hash)

        self.assertIsInstance(exported, MappingProxyType)
        self.assertIsInstance(exported["rows"][0], MappingProxyType)
        self.assertIsInstance(exported["rows"][0]["values"], MappingProxyType)
        with self.assertRaises(TypeError):
            exported["rows"] = ()
        with self.assertRaises(TypeError):
            exported["rows"][0]["reviewer"] = "tampered"
        with self.assertRaises(TypeError):
            exported["rows"][0]["values"]["amount"] = "999"

    def test_saved_mapping_creates_remapped_review_batch_with_row_provenance(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "DATE,AMT\n2026-12-01,-4.25\n")
        inbox.save_mapping("bank-basic", {"date": "DATE", "amount": "AMT"})
        mapped = inbox.apply_mapping(batch.source.content_hash, " bank-basic ")
        self.assertEqual(mapped.rows[0].values["amount"], "-4.25")
        self.assertEqual(mapped.rows[0].row_number, 2)
        inbox.review_row(mapped.source.content_hash, mapped.rows[0].row_hash,
                         ImportDecision.ACCEPT, "reviewer")
        self.assertEqual(inbox.approved_rows(mapped.source.content_hash), mapped.rows)
        with self.assertRaises(ValueError):
            inbox.save_mapping("ambiguous", {" amount ": "AMT", "amount": "DATE"})

    def test_mapped_approval_export_retains_original_source_hash(self):
        inbox = ImportInbox()
        original = inbox.import_csv("bank.csv", "DATE,AMT\n2026-12-01,-4.25\n")
        inbox.save_mapping("bank-basic", {"date": "DATE", "amount": "AMT"})
        mapped = inbox.apply_mapping(original.source.content_hash, "bank-basic")
        inbox.review_row(mapped.source.content_hash, mapped.rows[0].row_hash,
                         ImportDecision.ACCEPT, "reviewer")

        exported = inbox.approved_export(mapped.source.content_hash)

        self.assertEqual(exported["original_source_hash"], original.source.content_hash)
        self.assertEqual(exported["source"]["content_hash"], mapped.source.content_hash)

    def test_saved_mapping_does_not_merge_distinct_source_provenance(self):
        inbox = ImportInbox()
        first = inbox.import_csv("first.csv", "DATE,AMT,NOTE\n2026-12-01,4.25,one\n")
        second = inbox.import_csv("second.csv", "DATE,AMT,NOTE\n2026-12-01,4.25,two\n")
        inbox.save_mapping("bank-basic", {"date": "DATE", "amount": "AMT"})

        mapped_first = inbox.apply_mapping(first.source.content_hash, "bank-basic")
        mapped_second = inbox.apply_mapping(second.source.content_hash, "bank-basic")

        self.assertNotEqual(mapped_first.source.content_hash, mapped_second.source.content_hash)
        self.assertEqual(mapped_first.source.source_id,
                         f"{first.source.source_id}:mapping:bank-basic")
        self.assertEqual(mapped_second.source.source_id,
                         f"{second.source.source_id}:mapping:bank-basic")

    def test_batch_reversal_is_actor_attributed_and_preserves_original_rows(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n")
        reversal = inbox.reverse_batch(batch.source.content_hash, "reviewer-1")
        self.assertEqual(reversal["source_hash"], batch.source.content_hash)
        self.assertEqual(reversal["actor"], "reviewer-1")
        self.assertEqual(len(inbox.batches[0].rows), 1)
        with self.assertRaises(ValueError):
            inbox.reverse_batch(batch.source.content_hash, "reviewer-2")

    def test_reversed_batch_cannot_be_exported_for_posting(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n")
        inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                         ImportDecision.ACCEPT, "reviewer")
        inbox.reverse_batch(batch.source.content_hash, "reviewer")
        with self.assertRaises(ValueError):
            inbox.approved_export(batch.source.content_hash)

    def test_reversed_batch_cannot_be_mapped_back_into_review(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "DATE,AMT\n2026-12-01,-4.25\n")
        inbox.save_mapping("bank-basic", {"date": "DATE", "amount": "AMT"})
        inbox.reverse_batch(batch.source.content_hash, "reviewer")

        with self.assertRaises(ValueError):
            inbox.apply_mapping(batch.source.content_hash, "bank-basic")

    def test_conflicting_batch_cannot_be_mapped_into_posting_review(self):
        inbox = ImportInbox()
        inbox.import_csv("bank.csv", "DATE,AMT\n2026-12-01,-4.25\n")
        conflict = inbox.import_csv("bank.csv", "DATE,AMT\n2026-12-01,-9.99\n")
        inbox.save_mapping("bank-basic", {"date": "DATE", "amount": "AMT"})

        with self.assertRaises(ValueError):
            inbox.apply_mapping(conflict.source.content_hash, "bank-basic")

    def test_reversal_history_is_immutable(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("history.csv", "amount\n1\n")
        inbox.reverse_batch(batch.source.content_hash, "actor-1")
        with self.assertRaises(TypeError):
            inbox.reversals[0]["actor"] = "tampered"
        self.assertEqual(inbox.reversals[0]["actor"], "actor-1")

    def test_import_review_honors_company_scope(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n")
        permissions = UserPermissions("reviewer", Role.BOOKKEEPER, ("company-1",))
        with self.assertRaises(PermissionDenied):
            inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash,
                             ImportDecision.ACCEPT, "reviewer", permissions=permissions,
                             company_id="company-2")

    def test_approved_import_rows_honor_company_scope(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n")
        inbox.review_row(batch.source.content_hash, batch.rows[0].row_hash, ImportDecision.ACCEPT, "reviewer")
        permissions = UserPermissions("reviewer", Role.BOOKKEEPER, ("company-1",))
        with self.assertRaises(PermissionDenied):
            inbox.approved_rows(batch.source.content_hash, permissions=permissions, company_id="company-2")

    def test_import_review_summary_honors_company_scope(self):
        inbox = ImportInbox()
        batch = inbox.import_csv("bank.csv", "date,amount\n2026-12-01,-4.25\n")
        permissions = UserPermissions("reviewer", Role.BOOKKEEPER, ("company-1",))
        with self.assertRaises(PermissionDenied):
            inbox.review_summary(batch.source.content_hash, permissions=permissions,
                                 company_id="company-2")

    def test_qif_import_retains_transactions_for_review(self):
        inbox = ImportInbox()
        batch = inbox.import_qif("bank.qif", "!Type:Bank\nD12/01/2026\nT-4.25\nPCoffee\n^")
        self.assertEqual(batch.source.source_type, "qif")
        self.assertEqual(batch.rows[0].values["payee"], "Coffee")
        self.assertEqual(batch.rows[0].values["amount"], "-4.25")

    def test_ofx_import_retains_bank_transaction_fields(self):
        inbox = ImportInbox()
        batch = inbox.import_ofx("bank.ofx", """<OFX><BANKTRANLIST><STMTTRN>
            <TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20261201120000</DTPOSTED>
            <TRNAMT>-4.25</TRNAMT><FITID>fit-1</FITID><NAME>Coffee</NAME>
            </STMTTRN></BANKTRANLIST></OFX>""")
        self.assertEqual(batch.source.source_type, "ofx")
        self.assertEqual(batch.rows[0].values["fitid"], "fit-1")

    def test_ofx_sgml_import_retains_unclosed_field_values(self):
        batch = ImportInbox().import_ofx("bank.ofx", """OFXHEADER:100
DATA:OFXSGML
VERSION:102
<OFX>
<BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT
<DTPOSTED>20261201120000
<TRNAMT>-4.25
<FITID>fit-sgml
<NAME>Coffee &amp; Tea
</STMTTRN></BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>""")

        self.assertEqual(batch.rows[0].values["fitid"], "fit-sgml")
        self.assertEqual(batch.rows[0].values["name"], "Coffee & Tea")

    def test_iif_import_retains_transaction_rows_for_review(self):
        inbox = ImportInbox()
        batch = inbox.import_iif("journal.iif", "!TRNS\tTRNSTYPE\tDATE\tACCNT\tAMOUNT\n"
                                 "TRNS\tPAYMENT\t12/01/2026\tBank\t-4.25\n"
                                 "!SPLITS\tACCNT\tAMOUNT\n"
                                 "SPLITS\tMeals\t4.25\n")
        self.assertEqual(batch.source.source_type, "iif")
        self.assertEqual(batch.rows[0].values["amount"], "-4.25")

    def test_qbo_import_uses_distinct_source_type(self):
        inbox = ImportInbox()
        batch = inbox.import_qbo("bank.qbo", "<OFX><BANKTRANLIST><STMTTRN>"
                                 "<DTPOSTED>20261201</DTPOSTED><TRNAMT>-4.25</TRNAMT>"
                                 "<FITID>fit-qbo</FITID></STMTTRN></BANKTRANLIST></OFX>")
        self.assertEqual(batch.source.source_type, "qbo")

    def test_qfx_import_uses_distinct_source_type(self):
        inbox = ImportInbox()
        batch = inbox.import_qfx("bank.qfx", "<OFX><BANKTRANLIST><STMTTRN>"
                                 "<DTPOSTED>20261201</DTPOSTED><TRNAMT>-4.25</TRNAMT>"
                                 "<FITID>fit-qfx</FITID></STMTTRN></BANKTRANLIST></OFX>")
        self.assertEqual(batch.source.source_type, "qfx")
        self.assertEqual(batch.rows[0].values["fitid"], "fit-qfx")

    def test_xlsx_import_reads_first_sheet_values_for_review(self):
        workbook = BytesIO()
        with ZipFile(workbook, "w", ZIP_DEFLATED) as archive:
            archive.writestr("xl/workbook.xml", "<workbook><sheets><sheet name='Sheet1' sheetId='1' r:id='rId1'/></sheets></workbook>")
            archive.writestr("xl/_rels/workbook.xml.rels", "<Relationships><Relationship Id='rId1' Target='worksheets/sheet1.xml'/></Relationships>")
            archive.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData><row><c t='inlineStr'><is><t>date</t></is></c><c t='inlineStr'><is><t>amount</t></is></c></row><row><c t='inlineStr'><is><t>2026-12-01</t></is></c><c t='inlineStr'><is><t>-4.25</t></is></c></row></sheetData></worksheet>")
        batch = ImportInbox().import_xlsx("bank.xlsx", workbook.getvalue())
        self.assertEqual(batch.source.source_type, "xlsx")
        self.assertEqual(batch.rows[0].values["amount"], "-4.25")

    def test_xlsx_import_resolves_shared_string_cells(self):
        workbook = BytesIO()
        with ZipFile(workbook, "w", ZIP_DEFLATED) as archive:
            archive.writestr("xl/sharedStrings.xml", "<sst><si><t>date</t></si><si><t>amount</t></si><si><t>2026-12-01</t></si><si><t>-4.25</t></si></sst>")
            archive.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData><row><c t='s'><v>0</v></c><c t='s'><v>1</v></c></row><row><c t='s'><v>2</v></c><c t='s'><v>3</v></c></row></sheetData></worksheet>")

        batch = ImportInbox().import_xlsx("bank.xlsx", workbook.getvalue())

        self.assertEqual(batch.rows[0].values["date"], "2026-12-01")
        self.assertEqual(batch.rows[0].values["amount"], "-4.25")

    def test_xlsx_import_preserves_omitted_blank_columns(self):
        workbook = BytesIO()
        with ZipFile(workbook, "w", ZIP_DEFLATED) as archive:
            archive.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData><row><c r='A1' t='inlineStr'><is><t>date</t></is></c><c r='B1' t='inlineStr'><is><t>memo</t></is></c><c r='C1' t='inlineStr'><is><t>amount</t></is></c></row><row><c r='A2' t='inlineStr'><is><t>2026-12-01</t></is></c><c r='C2'><v>-4.25</v></c></row></sheetData></worksheet>")

        batch = ImportInbox().import_xlsx("bank.xlsx", workbook.getvalue())

        self.assertEqual(batch.rows[0].values["memo"], "")
        self.assertEqual(batch.rows[0].values["amount"], "-4.25")

    def test_pdf_import_retains_page_rows_for_review(self):
        report = ReportEngine().build(
            (SourcePosting("cash", "ASSET", "100.00", date(2026, 1, 1), "source", "cash"),),
            basis="cash", generation=1, book_hash="a" * 64)
        batch = ImportInbox().import_pdf("report.pdf", export_pdf(report))
        self.assertEqual(batch.source.source_type, "pdf")
        self.assertTrue(any(row.values["page"] == "1" for row in batch.rows))

    def test_format_recognition_uses_extension_and_signatures(self):
        inbox = ImportInbox()
        self.assertEqual(inbox.recognize_format("bank.qfx", b"<OFX>"), "qfx")
        self.assertEqual(inbox.recognize_format("report.bin", b"%PDF-1.7"), "pdf")
        self.assertEqual(inbox.recognize_format_details("bank.qfx", b"<OFX>")['confidence'], "signature")
        self.assertEqual(inbox.recognize_format_details("report.bin", b"%PDF-1.7")['score'], 0.99)
        self.assertEqual(inbox.recognize_format_details("report.bin", b"%PDF-1.7")['reason'], "pdf_signature")
        with self.assertRaises(ValueError):
            inbox.recognize_format("unknown.bin", b"data")

    def test_format_recognition_detects_legacy_ofx_header(self):
        details = ImportInbox().recognize_format_details(
            "bank.data", b"OFXHEADER:100\nDATA:OFXSGML\n<OFX>")
        self.assertEqual(details["format"], "ofx")
        self.assertEqual(details["reason"], "ofx_signature")

    def test_format_recognition_uses_content_for_unknown_extensions_and_flags_uncertainty(self):
        inbox = ImportInbox()
        csv_content = b"date,amount\n2026-12-01,-4.25\n"
        details = inbox.recognize_format_details("statement.data", csv_content)
        self.assertEqual(details["format"], "csv")
        self.assertTrue(details["review_required"])
        self.assertEqual(details["confidence"], "content")
        self.assertEqual(inbox.recognize_format("bank.csv", b"<OFX><BANKMSGSRSV1>"), "ofx")

    def test_format_recognition_identifies_qif_iif_and_clipboard_contents(self):
        inbox = ImportInbox()
        self.assertEqual(inbox.recognize_format("legacy.data", b"!Type:Bank\nD12/01/2026\nT-5.00\n^"),
                         "qif")
        self.assertEqual(inbox.recognize_format("export.data", b"!TRNS\tDATE\tAMOUNT\nTRNS\t2026-12-01\t-5.00"),
                         "iif")
        clipboard = inbox.recognize_format_details("paste.data", b"date\tamount\n2026-12-01\t-5.00")
        self.assertEqual(clipboard["format"], "clipboard")
        self.assertTrue(clipboard["review_required"])

    def test_incorrect_or_unverified_extension_requires_manual_review(self):
        details = ImportInbox().recognize_format_details("bank.csv", b"date,amount\n")
        self.assertEqual(details["confidence"], "extension")
        self.assertEqual(details["score"], 0.65)
        self.assertTrue(details["review_required"])

    def test_import_content_retains_recognition_evidence(self):
        batch = ImportInbox().import_content(
            "statement.data", b"date,amount\n2026-12-01,-4.25\n")
        self.assertEqual(batch.recognition["format"], "csv")
        self.assertTrue(batch.recognition["review_required"])

    def test_import_content_routes_semicolon_csv_using_detected_delimiter(self):
        batch = ImportInbox().import_content(
            "bank.csv", b"date;amount\n2026-12-01;-4.25\n")
        self.assertEqual(batch.recognition["delimiter"], ";")
        self.assertEqual(batch.rows[0].values["amount"], "-4.25")

    def test_import_recognition_evidence_survives_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "import-batches.sqlite"
            inbox = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            batch = inbox.import_content("statement.data", b"date,amount\n2026-12-01,-4.25\n")
            restarted = ImportInbox(batch_store=SQLiteImportBatchStore(path))
            self.assertEqual(restarted.batches[0].recognition, batch.recognition)

    def test_import_content_routes_recognized_files_into_review(self):
        inbox = ImportInbox()
        batch = inbox.import_content("bank.csv", b"date,amount\n2026-12-01,-4.25\n")
        self.assertEqual(batch.source.source_type, "csv")
        self.assertEqual(batch.rows[0].values["amount"], "-4.25")
        ofx = inbox.import_content("bank.ofx", b"<OFX><BANKTRANLIST><STMTTRN>"
                                   b"<DTPOSTED>20261201</DTPOSTED><TRNAMT>-4.25</TRNAMT>"
                                   b"<FITID>fit-dispatch</FITID></STMTTRN></BANKTRANLIST></OFX>")
        self.assertEqual(ofx.source.source_type, "ofx")

    def test_import_content_rejects_non_utf8_text(self):
        with self.assertRaises(ValueError):
            ImportInbox().import_content("bank.csv", b"date,amount\n\xff")


if __name__ == "__main__":
    unittest.main()
