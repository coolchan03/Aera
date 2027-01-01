"""Tests for the second batch: attachments, benchmarks, backups, AI proposals, Taxora import, rekey."""
import base64
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aera import ai_service, backup, backup_schedule, encryption, security
from aera.attachment_store import (AttachmentStoreError, add_attachment, delete_attachment,
                                   list_attachments, read_attachment, verify_all)
from aera.benchmark_store import (delete_benchmark, list_benchmarks, save_benchmark)
from aera.benchmarks import BenchmarkError, BenchmarkRecord
from aera.company import CompanyService
from aera.storage import CompanyLocked, CompanyStore
from aera.taxora_import import TaxoraImportError, book_sha256, import_adjustments
from tests.test_company import WorkflowOnlyEngine

BANK, INCOME = "a" * 32, "b" * 32


class Base(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-full-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Company.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.store = self.service.create(self.path, name="Synthetic full scope")
        self.company = self.store.read().metadata["company_id"]


class AttachmentStoreTests(Base):
    def test_add_read_list_delete_and_verify(self):
        first = add_attachment(self.store, "tx-1", "receipt.txt", b"synthetic receipt", added_by="alice")
        add_attachment(self.store, "tx-1", "invoice.pdf", b"%PDF-synthetic")
        add_attachment(self.store, "tx-2", "other.txt", b"other content")
        self.assertEqual(len(list_attachments(self.store)), 3)
        self.assertEqual(len(list_attachments(self.store, "tx-1")), 2)
        self.assertNotIn("content_b64", first)
        record, data = read_attachment(self.store, first["attachment_id"])
        self.assertEqual(data, b"synthetic receipt")
        self.assertEqual(record["sha256"], first["sha256"])
        self.assertEqual(verify_all(self.store), 3)
        delete_attachment(self.store, first["attachment_id"])
        self.assertEqual(len(list_attachments(self.store, "tx-1")), 1)

    def test_bad_input_is_refused(self):
        add_attachment(self.store, "tx-1", "a.txt", b"same bytes")
        with self.assertRaises(AttachmentStoreError):
            add_attachment(self.store, "tx-1", "b.txt", b"same bytes")  # duplicate content
        with self.assertRaises(AttachmentStoreError):
            add_attachment(self.store, "tx-1", "../escape.txt", b"x")
        with self.assertRaises(AttachmentStoreError):
            add_attachment(self.store, "tx-1", "empty.txt", b"")
        with self.assertRaises(AttachmentStoreError):
            read_attachment(self.store, "missing")

    def test_tampered_content_is_detected(self):
        record = add_attachment(self.store, "tx-1", "a.txt", b"original bytes")
        from aera.company_records import load_state, update_group
        from aera.records_store import encode_records

        def tamper(rows):
            rows[0]["content_b64"] = base64.b64encode(b"changed bytes!").decode()
            return rows, None

        update_group(self.store, "attachments", list, tamper)
        with self.assertRaises(AttachmentStoreError):
            read_attachment(self.store, record["attachment_id"])


class BenchmarkStoreTests(Base):
    def test_save_compare_delete(self):
        record = BenchmarkRecord("net_income", D("100.00"), "USD", "Synthetic source", "2026-01-01", "Synthetic only")
        save_benchmark(self.store, record)
        self.assertEqual(list_benchmarks(self.store), [record])
        comparison = __import__("aera.benchmark_store", fromlist=["compare_metric"]).compare_metric(
            self.store, "net_income", D("120.00"))
        self.assertEqual(comparison[0]["difference"], D("20.00"))
        delete_benchmark(self.store, "net_income", "2026-01-01")
        self.assertEqual(list_benchmarks(self.store), [])
        with self.assertRaises(BenchmarkError):
            delete_benchmark(self.store, "net_income", "2026-01-01")


class BackupRotationTests(Base):
    def test_rotation_keeps_newest_and_removes_oldest(self):
        root = Path(self.folder.name) / "backups"
        created = []
        for day in (1, 2, 3):
            result = backup.backup_company(self.path, root, now=datetime(2026, 1, day, tzinfo=timezone.utc))
            created.append(Path(result["folder"]))
        removed = backup.rotate_backups(root, 2)
        self.assertEqual(removed, [str(created[0])])
        remaining = sorted(p.name for p in root.iterdir() if p.is_dir())
        self.assertEqual(len(remaining), 2)
        self.assertNotIn(created[0].name, remaining)

    def test_encrypted_company_backup_verifies_with_password_only(self):
        path = Path(self.folder.name) / "Locked.aera"
        CompanyService(WorkflowOnlyEngine()).create(path, name="Synthetic locked", password="synthetic-pass-1")
        result = backup.backup_company(path, Path(self.folder.name) / "backups")
        encryption.forget_key(path)
        encryption.forget_key(Path(result["folder"]) / path.name)
        with self.assertRaises(backup.BackupError):
            backup.verify_backup(result["folder"])
        manifest = backup.verify_backup(result["folder"], password="synthetic-pass-1")
        self.assertEqual(manifest["company_id"], result["company_id"])

    def test_schedule_saves_runs_once_and_rejects_company_folder(self):
        import shutil
        external = Path(self.folder.name).parent / ("aera-external-" + uuid4().hex)
        external.mkdir()
        self.addCleanup(shutil.rmtree, external, True)
        with self.assertRaises(backup_schedule.ScheduleError):
            backup_schedule.save_schedule(self.store, self.folder.name)
        backup_schedule.save_schedule(self.store, str(external), keep=2, interval_days=7)
        moment = datetime(2026, 2, 1, tzinfo=timezone.utc)
        first = backup_schedule.run_due_backup(self.store, now=moment)
        self.assertTrue(first["ran"])
        second = backup_schedule.run_due_backup(self.store, now=moment)
        self.assertFalse(second["ran"])
        forced = backup_schedule.run_due_backup(self.store, now=moment + timedelta(seconds=1), force=True)
        self.assertTrue(forced["ran"])
        self.assertLessEqual(len([p for p in external.iterdir() if p.is_dir()]), 2)


class AiTests(unittest.TestCase):
    def test_keyword_fallback_proposes_without_posting(self):
        accounts = [{"account_id": "a" * 32, "name": "Bank"}, {"account_id": "b" * 32, "name": "Sales"}]
        proposal = ai_service.categorize_bank_lines(
            [{"date": "2026-02-01", "description": "customer sale", "amount": "25.00"}],
            accounts, use_llm=False)
        self.assertTrue(proposal["requires_approval"])
        self.assertFalse(proposal["approved"])
        self.assertTrue(proposal["posts_nothing"])
        self.assertEqual(proposal["lines"][0]["suggested_account_id"], "b" * 32)

    def test_bookkeeper_fallback_and_llm_used_when_given(self):
        fallback = ai_service.ask_bookkeeper("How do I reconcile?", {"company": "Synthetic"}, use_llm=False)
        self.assertIn("Reconciliation", fallback["answer"])
        self.assertFalse(fallback["used_ai"])
        answer = ai_service.ask_bookkeeper("Hello", {}, llm=lambda system, messages: "LLM reply")
        self.assertEqual(answer["answer"], "LLM reply")
        self.assertTrue(answer["used_ai"])


class TaxoraImportTests(Base):
    def _proposal(self, *, scope="financial_book", command_id=None, value="25.00"):
        return {
            "proposal_id": str(uuid4()), "company_id": self.company, "source_package_id": str(uuid4()),
            "source_book_sha256": "a" * 64, "scope": scope, "tax_year": 2026, "reason": "Synthetic adjustment",
            "source_company_generation": 0,
            "journal": {"command_id": command_id or str(uuid4()), "company_id": self.company,
                        "posted_on": "2026-12-31", "currency": "USD", "description": "Tax adjustment",
                        "kind": "journal", "splits": [
                            {"account_id": BANK, "value": value, "memo": "adj"},
                            {"account_id": INCOME, "value": "-" + value, "memo": "adj"}]},
        }

    def test_approved_proposal_posts_once_through_service(self):
        proposal = self._proposal()
        first = import_adjustments(self.service, self.path, [proposal], actor="synthetic-accountant", approved=True)
        self.assertEqual(len(first), 1)
        generation = CompanyStore(self.path).read().generation
        again = import_adjustments(self.service, self.path, [proposal], actor="synthetic-accountant", approved=True)
        self.assertEqual(again[0]["native_transaction_id"], first[0]["native_transaction_id"])
        self.assertEqual(CompanyStore(self.path).read().generation, generation)

    def test_refusals_write_nothing(self):
        before = CompanyStore(self.path).read()
        with self.assertRaises(TaxoraImportError):
            import_adjustments(self.service, self.path, [self._proposal()], actor="a", approved=False)
        with self.assertRaises(TaxoraImportError):
            import_adjustments(self.service, self.path, [self._proposal(scope="tax_only")], actor="a", approved=True)
        with self.assertRaises(TaxoraImportError):
            import_adjustments(self.service, self.path, [self._proposal(value="1.00")], actor="a", approved=True,
                               hash_books=lambda _postings: "b" * 64)
        bad = self._proposal()
        bad["company_id"] = str(uuid4())
        with self.assertRaises(TaxoraImportError):
            import_adjustments(self.service, self.path, [bad], actor="a", approved=True)
        self.assertEqual(CompanyStore(self.path).read(), before)


class RekeyTests(unittest.TestCase):
    def test_rekey_reencrypts_and_old_password_stops_working(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(prefix="aera-rekey-", dir=root)
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "Rekey.aera"
        service = CompanyService(WorkflowOnlyEngine())
        store = service.create(path, name="Synthetic rekey", password="old-password-1")
        store.save_records(json.dumps({"schema_version": 1, "collections": {"k": "v"}}))
        store.rekey("new-password-2")
        encryption.forget_key(path)
        self.addCleanup(lambda: encryption.forget_key(path))
        with self.assertRaises(encryption.EncryptionError):
            encryption.unlock_company(path, "old-password-1")
        encryption.unlock_company(path, "new-password-2")
        reopened = CompanyStore(path)
        self.assertEqual(reopened.read().native_payload, b"TEST-ONLY-NOT-GNUCASH")
        self.assertIn('"collections"', reopened.load_records())


if __name__ == "__main__":
    unittest.main()
