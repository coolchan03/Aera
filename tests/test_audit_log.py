"""Append-only, hash-chained audit log stored as the "audit" records group (synthetic fixtures, no native runtime)."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from aera import audit_log
from aera.audit_log import AuditError
from aera.company_records import load_state
from aera.records_store import RecordsError, decode_records, encode_records
from aera.storage import CompanyFormatError, CompanyStore, IdempotencyConflict

COMPANY = str(uuid4())
TX = "ab" * 16
ACCOUNT = "cd" * 16
SNAPSHOT = {"posted_on": "2026-11-30", "description": "Synthetic receipt",
            "splits": [{"account_id": ACCOUNT, "value": "125.25", "memo": ""}]}
CHANGED = {"posted_on": "2026-11-15", "description": "Corrected receipt",
           "splits": [{"account_id": ACCOUNT, "value": "200.00", "memo": ""}]}


def fields(**overrides):
    base = {"actor": "synthetic-test", "command_id": str(uuid4()), "action": "edit", "transaction_id": TX,
            "before": SNAPSHOT, "after": CHANGED, "reason": "Synthetic correction", "reconciled_touched": False}
    base.update(overrides)
    return base


class AuditChainTests(unittest.TestCase):
    def test_entries_carry_the_documented_fields_and_a_hash_chain(self):
        text, first = audit_log.append_entry(None, fields())
        text, second = audit_log.append_entry(text, fields(action="delete", before=CHANGED, after={}))
        entries = audit_log.verify_chain(audit_log.entries_of(text))
        self.assertEqual([e["sequence"] for e in entries], [1, 2])
        self.assertEqual(set(first) - {"previous_hash", "entry_hash"},
                         {"sequence", "timestamp", "actor", "command_id", "action", "transaction_id",
                          "before", "after", "reason", "reconciled_touched"})
        self.assertEqual(first["previous_hash"], "0" * 64)
        self.assertEqual(second["previous_hash"], first["entry_hash"])
        self.assertTrue(first["timestamp"].endswith("+00:00"))
        self.assertEqual(second["after"], {})

    def test_modified_entry_fails_verification(self):
        text, _ = audit_log.append_entry(None, fields())
        text, _ = audit_log.append_entry(text, fields())
        raw = json.loads(text)
        raw["audit"][0]["reason"] = "Changed after the fact"
        with self.assertRaises(AuditError):
            audit_log.verify_chain(raw["audit"])

    def test_removed_or_reordered_entries_fail_verification(self):
        text, _ = audit_log.append_entry(None, fields())
        text, _ = audit_log.append_entry(text, fields())
        entries = audit_log.entries_of(text)
        with self.assertRaises(AuditError):
            audit_log.verify_chain(entries[1:])
        with self.assertRaises(AuditError):
            audit_log.verify_chain(list(reversed(entries)))

    def test_a_recomputed_hash_after_editing_an_entry_still_breaks_the_chain(self):
        text, _ = audit_log.append_entry(None, fields())
        text, _ = audit_log.append_entry(text, fields())
        entries = audit_log.entries_of(text)
        forged = dict(entries[0], reason="Forged")
        forged.pop("entry_hash")
        forged["entry_hash"] = hashlib.sha256(json.dumps(forged, sort_keys=True, separators=(",", ":"))
                                              .encode()).hexdigest()
        with self.assertRaises(AuditError):
            audit_log.verify_chain([forged, entries[1]])

    def test_each_entry_is_validated(self):
        bad_cases = [
            fields(reason=""), fields(reason="   "), fields(action="rename"),
            fields(command_id="not-a-uuid"), fields(transaction_id="xyz"),
            fields(reconciled_touched="yes"), fields(actor=""),
            fields(action="delete", after=CHANGED), fields(action="edit", after={}),
            fields(action="edit", before={"posted_on": "2026-11-30", "description": "x"}),
        ]
        for case in bad_cases:
            with self.subTest(case=case):
                with self.assertRaises((AuditError, ValueError)):
                    audit_log.append_entry(None, case)

    def test_append_only_check_accepts_extensions_and_refuses_changes(self):
        old, _ = audit_log.append_entry(None, fields())
        grown, _ = audit_log.append_entry(old, fields())
        audit_log.check_append_only(old, grown)
        raw = json.loads(grown)
        raw["audit"][0]["actor"] = "someone-else"
        with self.assertRaises(AuditError):
            audit_log.check_append_only(old, json.dumps(raw))
        shorter = json.loads(grown)
        shorter["audit"] = []
        with self.assertRaises(AuditError):
            audit_log.check_append_only(grown, json.dumps(shorter))


class AuditRecordsGroupTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="audit-records-")
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic audit.aera"
        self.store = CompanyStore.create(self.path, {"company_id": COMPANY, "name": "Synthetic"}, b"native-bytes")

    def _records_row(self):
        connection = sqlite3.connect(self.path)
        try:
            return connection.execute("SELECT body, body_hash FROM records WHERE singleton=1").fetchone()
        finally:
            connection.close()

    def test_audit_group_round_trips_through_the_records_codec(self):
        text, _ = audit_log.append_entry(None, fields())
        decoded = decode_records(text)
        self.assertEqual(len(decoded["audit"]), 1)
        self.assertEqual(json.loads(encode_records(decoded))["audit"], json.loads(text)["audit"])

    def test_tampered_entry_fails_on_reload_of_the_company_file(self):
        text, _ = audit_log.append_entry(None, fields())
        text, _ = audit_log.append_entry(text, fields())
        self.store.save_records(text)
        body = self._records_row()[0]
        raw = json.loads(body)
        raw["audit"][0]["reason"] = "Edited on disk"
        forged_body = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        connection = sqlite3.connect(self.path)
        connection.execute("UPDATE records SET body=?, body_hash=? WHERE singleton=1",
                           (forged_body, hashlib.sha256(forged_body.encode("utf-8")).hexdigest()))
        connection.commit()
        connection.close()
        with self.assertRaises(RecordsError):
            load_state(CompanyStore(self.path))

    def test_raw_edit_without_rehash_is_detected_by_the_records_checksum(self):
        text, _ = audit_log.append_entry(None, fields())
        self.store.save_records(text)
        connection = sqlite3.connect(self.path)
        connection.execute("UPDATE records SET body=REPLACE(body, 'Synthetic correction', 'Edited')")
        connection.commit()
        connection.close()
        with self.assertRaises(CompanyFormatError):
            CompanyStore(self.path).load_records()

    def test_saving_records_that_drop_or_change_audit_entries_is_refused(self):
        text, _ = audit_log.append_entry(None, fields())
        self.store.save_records(text)
        before = self._records_row()
        without_audit = json.dumps({"schema_version": 1}, sort_keys=True, separators=(",", ":"))
        with self.assertRaises(AuditError):
            self.store.save_records(without_audit)
        raw = json.loads(text)
        raw["audit"][0]["reason"] = "Rewritten"
        with self.assertRaises(AuditError):
            self.store.save_records(json.dumps(raw, sort_keys=True, separators=(",", ":")))
        self.assertEqual(self._records_row(), before)


class AuditedPublishTests(unittest.TestCase):
    """Native payloads are opaque to the store, so these tests use synthetic bytes."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="audit-publish-")
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic publish.aera"
        self.store = CompanyStore.create(self.path, {"company_id": COMPANY, "name": "Synthetic"}, b"payload-0")
        self.generation = 0

    def _publish(self, command_id, payload=b"payload-1", request_hash="a" * 64, **audit_overrides):
        audit = {"action": "edit", "transaction_id": TX, "before": SNAPSHOT, "after": CHANGED,
                 "reason": "Synthetic correction", "reconciled_touched": False}
        audit.update(audit_overrides)
        return self.store.publish_audited_change(
            expected_generation=self.generation, command_id=command_id, request_hash=request_hash,
            native_payload=payload, native_transaction_id=TX, actor="synthetic-test", audit=audit)

    def _audit_entries(self):
        return audit_log.entries_of(self.store.load_records())

    def test_change_native_payload_receipt_and_audit_entry_are_written_together(self):
        command = str(uuid4())
        receipt = self._publish(command)
        snapshot = CompanyStore(self.path).read()
        self.assertEqual(snapshot.generation, 1)
        self.assertEqual(snapshot.native_payload, b"payload-1")
        self.assertEqual(receipt.command_id, command)
        entries = self._audit_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["command_id"], command)
        self.assertEqual(entries[0]["transaction_id"], TX)

    def test_retry_with_the_same_command_id_creates_no_second_audit_entry(self):
        command = str(uuid4())
        first = self._publish(command)
        again = self.store.publish_audited_change(
            expected_generation=1, command_id=command, request_hash="a" * 64, native_payload=b"payload-1",
            native_transaction_id=TX, actor="synthetic-test",
            audit={"action": "edit", "transaction_id": TX, "before": SNAPSHOT, "after": CHANGED,
                   "reason": "Synthetic correction", "reconciled_touched": False})
        self.assertEqual(again, first)
        self.assertEqual(len(self._audit_entries()), 1)
        self.assertEqual(CompanyStore(self.path).read().generation, 1)

    def test_same_command_id_with_different_content_is_a_conflict(self):
        command = str(uuid4())
        self._publish(command)
        with self.assertRaises(IdempotencyConflict):
            self._publish(command, request_hash="b" * 64)

    def test_audit_write_failure_leaves_the_prior_state_and_reports_no_completion(self):
        before = CompanyStore(self.path).read()
        command = str(uuid4())
        with mock.patch.object(audit_log, "append_entry", side_effect=OSError("forced audit failure")):
            with self.assertRaises(OSError):
                self._publish(command)
        after = CompanyStore(self.path).read()
        self.assertEqual(after.generation, before.generation)
        self.assertEqual(after.native_payload, before.native_payload)
        self.assertEqual(self.store.load_records(), None)
        self.assertIsNone(self.store.get_receipt(command, "a" * 64))
        # A later retry with the same command ID performs the whole change exactly once.
        self._publish(command)
        self.assertEqual(len(self._audit_entries()), 1)
        self.assertEqual(CompanyStore(self.path).read().generation, 1)

    def test_delete_entry_has_an_empty_after_snapshot(self):
        self._publish(str(uuid4()), payload=b"payload-2", action="delete", before=SNAPSHOT, after={})
        entry = self._audit_entries()[0]
        self.assertEqual(entry["action"], "delete")
        self.assertEqual(entry["after"], {})
        self.assertEqual(entry["before"], SNAPSHOT)


if __name__ == "__main__":
    unittest.main()
