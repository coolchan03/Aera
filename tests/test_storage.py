from contextlib import closing
import hashlib
import json
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from aera.storage import (CompanyStore, RevisionConflict, IdempotencyConflict,
                          CompanyFormatError, CompanyEncryptionError, PeriodLocked)
from aera.permissions import PermissionDenied, Role, UserPermissions
from test_validation import COMPANY, COMMAND

META = {"company_id": COMPANY, "name": "Synthetic company", "currency": "USD",
        "fraction": 100, "template": "business", "fiscal_year_start_month": 1,
        "protection": "plaintext-development", "engine": "test-double-only"}
HASH = hashlib.sha256(b"synthetic command").hexdigest()
NATIVE_ID = "cccccccccccccccccccccccccccccccc"

class StorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime = Path(__file__).resolve().parents[1] / ".runtime"
        runtime.mkdir(exist_ok=True)
        cls.tmp = tempfile.TemporaryDirectory(prefix="storage-tests-", dir=runtime)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.path = Path(self.tmp.name) / (self._testMethodName + ".aera")
        self.store = CompanyStore.create(self.path, META, b"opaque native fixture v1")

    def publish(self, **changes):
        args = dict(expected_generation=0, command_id=COMMAND, request_hash=HASH,
                    native_payload=b"opaque native fixture v2", native_transaction_id=NATIVE_ID,
                    actor="synthetic-test", posted_on=date(2026, 11, 30))
        args.update(changes)
        return self.store.publish(**args)

    def test_reopen_preserves_native_bytes_metadata_and_digest(self):
        snapshot = CompanyStore(self.path).read()
        self.assertEqual(snapshot.generation, 0)
        self.assertEqual(snapshot.native_payload, b"opaque native fixture v1")
        self.assertEqual(snapshot.metadata["company_id"], COMPANY)
        self.assertEqual(snapshot.payload_hash, hashlib.sha256(snapshot.native_payload).hexdigest())
        with closing(sqlite3.connect(self.path)) as db, db:
            tables = {row[0] for row in db.execute("select name from sqlite_master where type='table'")}
        self.assertNotIn("balances", tables)
        self.assertNotIn("transactions", tables)

    def test_company_read_enforces_optional_company_scope(self):
        viewer = UserPermissions("viewer", Role.VIEWER, (COMPANY,))
        self.assertEqual(self.store.read(permissions=viewer, company_id=COMPANY).metadata["company_id"], COMPANY)
        with self.assertRaises(CompanyFormatError):
            self.store.read(permissions=viewer,
                            company_id="99999999-9999-4999-8999-999999999999")

    def test_snapshot_metadata_is_defensive_against_caller_mutation(self):
        snapshot = self.store.read()
        snapshot.metadata["name"] = "tampered"
        self.assertEqual(self.store.read().metadata["name"], "Synthetic company")

    def test_creation_never_overwrites_existing_company(self):
        before = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            CompanyStore.create(self.path, META, b"replacement")
        self.assertEqual(self.path.read_bytes(), before)

    def test_opt_in_company_encryption_hides_sqlite_and_round_trips_writes(self):
        encrypted_path = Path(self.tmp.name) / "encrypted.aera"
        store = CompanyStore.create(encrypted_path, META, b"opaque native fixture v1",
                                    encryption_password="correct horse")
        raw = encrypted_path.read_bytes()
        self.assertTrue(raw.startswith(b"AERA-COMPANY-1\0"))
        self.assertNotIn(b"company_state", raw)
        with self.assertRaises(CompanyEncryptionError):
            CompanyStore(encrypted_path).read()
        with self.assertRaises(CompanyEncryptionError):
            CompanyStore(encrypted_path, "wrong horse").read()
        reopened = CompanyStore(encrypted_path, "correct horse")
        self.assertEqual(reopened.read().native_payload, b"opaque native fixture v1")
        self.assertEqual(reopened.rename("Encrypted", actor="tester", expected_generation=0), 1)
        self.assertEqual(CompanyStore(encrypted_path, "correct horse").read().metadata["name"],
                         "Encrypted")

    def test_encrypted_company_key_rotation_is_atomic_and_requires_old_key(self):
        encrypted_path = Path(self.tmp.name) / "rotate-encrypted.aera"
        store = CompanyStore.create(encrypted_path, META, b"opaque native fixture v1",
                                    encryption_password="old password")
        before = CompanyStore(encrypted_path, "old password").read().native_payload
        store.rotate_encryption_key("new password")
        self.assertEqual(store.read().native_payload, before)
        with self.assertRaises(CompanyEncryptionError):
            CompanyStore(encrypted_path, "old password").read()
        self.assertEqual(CompanyStore(encrypted_path, "new password").read().native_payload, before)

    def test_company_password_rejects_tampering_and_rotates_authenticated_access(self):
        encrypted_path = Path(self.tmp.name) / "authenticated-company.aera"
        store = CompanyStore.create(encrypted_path, META, b"synthetic authenticated native bytes",
                                    encryption_password="first secure password")
        original = encrypted_path.read_bytes()
        for password in (None, "incorrect secure password"):
            with self.subTest(password=password), self.assertRaises(CompanyEncryptionError):
                CompanyStore(encrypted_path, password).read()
        tampered = bytearray(original)
        tampered[-1] ^= 0x01
        encrypted_path.write_bytes(tampered)
        with self.assertRaises(CompanyEncryptionError):
            CompanyStore(encrypted_path, "first secure password").read()
        encrypted_path.write_bytes(original)
        store.rotate_encryption_key("second secure password")
        self.assertNotEqual(encrypted_path.read_bytes(), original)
        self.assertEqual(CompanyStore(encrypted_path, "second secure password").read().native_payload,
                         b"synthetic authenticated native bytes")
        with self.assertRaises(CompanyEncryptionError):
            CompanyStore(encrypted_path, "first secure password").read()

    def test_company_store_rotates_backup_key_without_changing_company_payload(self):
        envelope = self.store.create_backup("old-password", b"company-1")
        rotated = CompanyStore.rotate_backup(envelope, "old-password", "new-password", b"company-1")
        restored = Path(self.tmp.name) / "rotated-restore.aera"
        CompanyStore.restore_backup(restored, rotated, "new-password", b"company-1")
        self.assertEqual(CompanyStore(restored).read().native_payload, b"opaque native fixture v1")

    def test_backup_restore_can_preserve_encrypted_company_policy(self):
        source = Path(self.tmp.name) / "encrypted-source.aera"
        restored = Path(self.tmp.name) / "encrypted-restored.aera"
        CompanyStore.create(source, META, b"opaque native fixture v1",
                            encryption_password="company password")
        envelope = CompanyStore(source, "company password").create_backup("backup password")
        CompanyStore.restore_backup(restored, envelope, "backup password",
                                    encryption_password="restored password")
        self.assertTrue(restored.read_bytes().startswith(b"AERA-COMPANY-1\0"))
        self.assertEqual(CompanyStore(restored, "restored password").read().native_payload,
                         b"opaque native fixture v1")
        with self.assertRaises(CompanyEncryptionError):
            CompanyStore(restored).read()

    def test_encrypted_policy_backup_cannot_be_restored_as_plaintext(self):
        source = Path(self.tmp.name) / "encrypted-policy-source.aera"
        restored = Path(self.tmp.name) / "unsafe-restore.aera"
        metadata = dict(META, security="encrypted-development")
        CompanyStore.create(source, metadata, b"opaque native fixture v1",
                            encryption_password="company password")
        envelope = CompanyStore(source, "company password").create_backup("backup password")
        with self.assertRaises(CompanyEncryptionError):
            CompanyStore.restore_backup(restored, envelope, "backup password")
        self.assertFalse(restored.exists())

    def test_atomic_publication_is_durable_and_idempotent(self):
        first = self.publish()
        self.assertEqual(first.generation, 1)
        again = CompanyStore(self.path).publish(expected_generation=0, command_id=COMMAND,
            request_hash=HASH, native_payload=b"ignored retry payload",
            native_transaction_id=NATIVE_ID, actor="synthetic-test", posted_on=date(2026, 11, 30))
        self.assertEqual(first, again)
        snapshot = self.store.read()
        self.assertEqual(snapshot.native_payload, b"opaque native fixture v2")
        self.assertEqual(len(self.store.audit_events()), 2)

    def test_reused_id_with_different_request_is_rejected(self):
        self.publish()
        with self.assertRaises(IdempotencyConflict):
            self.publish(request_hash=hashlib.sha256(b"changed").hexdigest())
        self.assertEqual(self.store.read().generation, 1)

    def test_receipt_lookup_requires_canonical_hash(self):
        with self.assertRaises(ValueError):
            self.store.get_receipt(COMMAND, "not-a-hash")

    def test_receipt_and_audit_reads_enforce_company_scope(self):
        self.publish()
        viewer = UserPermissions("viewer", Role.VIEWER, (COMPANY,))
        self.assertIsNotNone(self.store.get_receipt(
            COMMAND, HASH, permissions=viewer, company_id=COMPANY))
        self.assertTrue(self.store.audit_events(permissions=viewer, company_id=COMPANY))
        with self.assertRaises(CompanyFormatError):
            self.store.audit_events(
                permissions=viewer,
                company_id="99999999-9999-4999-8999-999999999999")

    def test_optimistic_revision_prevents_lost_updates(self):
        self.publish()
        with self.assertRaises(RevisionConflict):
            self.publish(command_id="44444444-4444-4444-8444-444444444444")
        self.assertEqual(self.store.read().native_payload, b"opaque native fixture v2")

    def test_audit_write_failure_rolls_back_native_payload_and_receipt(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON audit_events "
                       "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.publish()
        self.assertEqual(self.store.read().generation, 0)
        self.assertEqual(self.store.read().native_payload, b"opaque native fixture v1")
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM receipts").fetchone()[0], 0)

    def test_draft_autosave_recovers_and_rejects_stale_edit(self):
        revision = self.store.save_draft("entry-1", {"description": "", "splits": ["unfinished"]}, 0)
        self.assertEqual(revision, 1)
        reopened = CompanyStore(self.path)
        self.assertEqual(reopened.get_draft("entry-1")["payload"]["splits"], ["unfinished"])
        self.assertEqual(reopened.read().generation, 0)
        self.assertEqual(reopened.save_draft("entry-1", {"description": "continued"}, 1), 2)
        with self.assertRaises(RevisionConflict):
            reopened.save_draft("entry-1", {"description": "stale"}, 1)
        self.assertEqual(reopened.get_draft("entry-1")["payload"]["description"], "continued")

    def test_draft_ids_are_normalized_across_lifetime_operations(self):
        self.assertEqual(self.store.save_draft(" entry-1 ", {"value": 1}, 0), 1)
        self.assertEqual(self.store.get_draft("entry-1")["draft_id"], "entry-1")

    def test_posting_draft_removal_is_atomic(self):
        self.store.save_draft("entry-1", {"description": "unposted"}, 0)
        self.publish(draft_id="entry-1", draft_revision=1)
        self.assertIsNone(self.store.get_draft("entry-1"))
        self.assertEqual(self.store.read().generation, 1)

    def test_draft_publication_commits_ledger_audit_receipt_and_consumption_together(self):
        self.store.save_draft("atomic-entry", {"command_id": COMMAND}, 0)
        receipt = self.publish(draft_id="atomic-entry", draft_revision=1)
        snapshot = CompanyStore(self.path).read()
        audit = CompanyStore(self.path).audit_events()
        self.assertEqual(snapshot.generation, 1)
        self.assertEqual(snapshot.native_payload, b"opaque native fixture v2")
        self.assertIsNone(CompanyStore(self.path).get_draft("atomic-entry"))
        self.assertEqual(audit[-1]["action"], "journal.posted")
        self.assertEqual(json.loads(audit[-1]["details"])["command_id"], COMMAND)
        self.assertEqual(CompanyStore(self.path).get_receipt(COMMAND, HASH), receipt)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM retired_draft_ids WHERE draft_id=?",
                                        ("atomic-entry",)).fetchone()[0], 1)

    def test_forced_exit_mid_publish_recovers_complete_old_or_new_revision(self):
        draft_id = "interrupted-publication"
        self.store.save_draft(draft_id, {"command_id": COMMAND}, 0)
        script = '''
import contextlib
import os
import sys
from datetime import date
from aera.storage import CompanyStore

store = CompanyStore(sys.argv[1])
@contextlib.contextmanager
def interrupted_write():
    with store._connection(write=True) as connection:
        yield connection
        os._exit(29)

store._write = interrupted_write
store.publish(expected_generation=0, command_id=sys.argv[2], request_hash=sys.argv[3],
              native_payload=b"candidate payload", native_transaction_id=sys.argv[4],
              actor="synthetic-test", posted_on=date(2026, 11, 30),
              draft_id=sys.argv[5], draft_revision=1)
'''
        command_id = "44444444-4444-4444-8444-444444444444"
        transaction_id = "55555555-5555-4555-8555-555555555555"
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        result = subprocess.run([sys.executable, "-c", script, str(self.path), command_id,
                                 HASH, transaction_id, draft_id], env=environment,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 29, result.stderr.decode("utf-8", "replace"))
        reopened = CompanyStore(self.path)
        snapshot = reopened.read()
        draft = reopened.get_draft(draft_id)
        receipt = reopened.get_receipt(command_id, HASH)
        events = reopened.audit_events()
        if snapshot.generation == 0:
            self.assertEqual(snapshot.native_payload, b"opaque native fixture v1")
            self.assertEqual(draft["revision"], 1)
            self.assertEqual(events, [])
            self.assertIsNone(receipt)
        else:
            self.assertEqual(snapshot.generation, 1)
            self.assertEqual(snapshot.native_payload, b"candidate payload")
            self.assertIsNone(draft)
            self.assertEqual([event["action"] for event in events],
                             ["company.created", "journal.posted"])
            self.assertIsNotNone(receipt)
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM retired_draft_ids WHERE draft_id=?",
                                            (draft_id,)).fetchone()[0], 1)

    def test_stale_draft_prevents_publication(self):
        self.store.save_draft("entry-1", {"description": "changed"}, 0)
        with self.assertRaises(RevisionConflict):
            self.publish(draft_id="entry-1", draft_revision=0)
        self.assertEqual(self.store.read().generation, 0)

    def test_draft_revision_requires_a_draft_id(self):
        with self.assertRaises(ValueError):
            self.publish(draft_revision=1)

    def test_publication_rejects_overlong_draft_ids(self):
        with self.assertRaises(ValueError):
            self.publish(draft_id="d" * 129, draft_revision=1)

    def test_period_lock_enforced_again_at_commit(self):
        self.store.close_period(date(2026, 11, 30), actor="synthetic-test", expected_generation=0)
        with self.assertRaises(PeriodLocked):
            self.publish(expected_generation=1)
        self.assertEqual(self.store.read().native_payload, b"opaque native fixture v1")
        with self.assertRaises(PeriodLocked):
            self.store.close_period(date(2026, 10, 31), actor="synthetic-test", expected_generation=1)

    def test_period_close_enforces_scoped_role_at_storage_boundary(self):
        viewer = UserPermissions("viewer", Role.VIEWER, (COMPANY,))
        with self.assertRaises(PermissionDenied):
            self.store.close_period(date(2026, 11, 30), actor="viewer",
                                    expected_generation=0, permissions=viewer,
                                    company_id=COMPANY)
        accountant = UserPermissions("accountant", Role.ACCOUNTANT, (COMPANY,))
        self.assertEqual(self.store.close_period(
            date(2026, 11, 30), actor="accountant", expected_generation=0,
            permissions=accountant, company_id=COMPANY), 1)

    def test_rename_enforces_scoped_role_at_storage_boundary(self):
        viewer = UserPermissions("viewer", Role.VIEWER, (COMPANY,))
        with self.assertRaises(PermissionDenied):
            self.store.rename("Denied", actor="viewer", expected_generation=0,
                              permissions=viewer, company_id=COMPANY)
        accountant = UserPermissions("accountant", Role.ACCOUNTANT, (COMPANY,))
        self.assertEqual(self.store.rename(
            "Renamed", actor="accountant", expected_generation=0,
            permissions=accountant, company_id=COMPANY), 1)

    def test_publish_enforces_scoped_role_at_storage_boundary(self):
        viewer = UserPermissions("viewer", Role.VIEWER, (COMPANY,))
        with self.assertRaises(PermissionDenied):
            self.publish(permissions=viewer, company_id=COMPANY)
        accountant = UserPermissions("accountant", Role.ACCOUNTANT, (COMPANY,))
        self.assertEqual(self.publish(permissions=accountant, company_id=COMPANY).generation, 1)

    def test_publish_retry_does_not_bypass_scoped_role(self):
        accountant = UserPermissions("accountant", Role.ACCOUNTANT, (COMPANY,))
        first = self.publish(permissions=accountant, company_id=COMPANY)
        viewer = UserPermissions("viewer", Role.VIEWER, (COMPANY,))
        with self.assertRaises(PermissionDenied):
            self.publish(permissions=viewer, company_id=COMPANY)
        self.assertEqual(self.store.get_receipt(COMMAND, HASH), first)

    def test_repeating_same_period_close_is_idempotent(self):
        self.assertEqual(self.store.close_period(date(2026, 11, 30), actor="synthetic-test",
                                                 expected_generation=0), 1)
        self.assertEqual(self.store.close_period(date(2026, 11, 30), actor="retry",
                                                 expected_generation=1), 1)
        self.assertEqual(len(self.store.audit_events()), 2)

    def test_corrupt_payload_and_unknown_schema_fail_closed(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE company_state SET native_payload=?", (b"tampered",))
        with self.assertRaises(CompanyFormatError):
            self.store.read()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaises(CompanyFormatError):
            CompanyStore(self.path).read()

    def test_open_missing_file_does_not_create_it(self):
        missing = Path(self.tmp.name) / "missing.aera"
        with self.assertRaises(FileNotFoundError):
            CompanyStore(missing).read()
        self.assertFalse(missing.exists())

    def test_draft_rejects_nonfinite_json(self):
        with self.assertRaises(ValueError):
            self.store.save_draft("bad", {"value": float("nan")}, 0)

    def test_storage_audit_actors_are_normalized(self):
        self.store.rename("Renamed", actor=" actor-1 ", expected_generation=0)
        self.store.close_period(date(2026, 12, 31), actor=" actor-2 ", expected_generation=1)
        events = self.store.audit_events()
        self.assertEqual(events[-2]["actor"], "actor-1")
        self.assertEqual(events[-1]["actor"], "actor-2")

    def test_publication_canonicalizes_uppercase_native_transaction_identity(self):
        receipt = self.publish(native_transaction_id=NATIVE_ID.upper())
        self.assertEqual(receipt.native_transaction_id,
                         "cccccccc-cccc-cccc-cccc-cccccccccccc")


if __name__ == "__main__":
    unittest.main()
