"""Audit log view helpers: saved database audit events and the verified hash-chained audit entries.
Synthetic fixtures only; no native runtime."""
import csv
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from uuid import uuid4

from aera import audit_log
from aera.audit_view import AuditViewError, audit_csv, audit_event_rows, audit_summary, chain_rows
from aera.storage import CompanyStore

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


class AuditEventRowsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="audit-view-")
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic audit view.aera"
        self.store = CompanyStore.create(self.path, {"company_id": COMPANY, "name": "Synthetic"},
                                         b"native-bytes")

    def test_creation_event_is_normalised(self):
        rows = audit_event_rows(self.store)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["action"], "company.created")
        self.assertEqual(row["actor"], "company-setup")
        self.assertEqual(row["generation"], 0)
        self.assertIn(f"company_id={COMPANY}", row["details"])
        self.assertEqual(row["before_hash"], "")
        self.assertTrue(row["after_hash"])
        self.assertTrue(row["when"])

    def test_events_are_newest_first_and_details_are_readable(self):
        self.store.close_period(date(2026, 12, 31), actor="synthetic-test", expected_generation=0)
        rows = audit_event_rows(self.store)
        self.assertEqual([r["action"] for r in rows], ["period.closed", "company.created"])
        self.assertGreater(rows[0]["sequence"], rows[1]["sequence"])
        self.assertEqual(rows[0]["details"], "closed_through=2026-12-31")
        self.assertEqual(rows[0]["actor"], "synthetic-test")
        self.assertEqual(rows[0]["generation"], 1)

    def test_missing_company_file_refuses_with_a_reason(self):
        with self.assertRaises(AuditViewError):
            audit_event_rows(CompanyStore(Path(self.folder.name) / "missing.aera"))

    def test_csv_quotes_and_round_trips(self):
        text = audit_csv([{"when": "2026-01-01T00:00:00+00:00", "action": "edit", "actor": "a,b",
                           "generation": 2, "details": 'say "hi"\nnext'}])
        self.assertTrue(text.startswith("when,action,actor,generation,details\n"))
        parsed = list(csv.reader(io.StringIO(text)))
        self.assertEqual(parsed[1], ["2026-01-01T00:00:00+00:00", "edit", "a,b", "2", 'say "hi"\nnext'])


class AuditChainRowsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="audit-chain-view-")
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Synthetic chain.aera"
        self.store = CompanyStore.create(self.path, {"company_id": COMPANY, "name": "Synthetic"},
                                         b"native-bytes")

    def test_missing_group_is_an_empty_chain_with_no_problem(self):
        self.assertEqual(chain_rows(self.store), ([], ""))
        summary = audit_summary(self.store)
        self.assertEqual((summary["chain"], summary["chain_count"], summary["chain_problem"]), ([], 0, ""))

    def test_verified_chain_returns_documented_rows_oldest_first(self):
        text, first = audit_log.append_entry(None, fields())
        text, second = audit_log.append_entry(text, fields(action="delete", before=CHANGED, after={}))
        self.store.save_records(text)
        rows, problem = chain_rows(self.store)
        self.assertEqual(problem, "")
        self.assertEqual([r["sequence"] for r in rows], [1, 2])
        self.assertEqual([r["action"] for r in rows], ["edit", "delete"])
        self.assertEqual(rows[0]["actor"], "synthetic-test")
        self.assertEqual(rows[0]["when"], first["timestamp"])
        self.assertIn("Synthetic correction", rows[0]["details"])
        self.assertIn(TX, rows[0]["details"])
        self.assertIn(first["command_id"], rows[0]["details"])
        self.assertNotIn("reconciled split touched", rows[0]["details"])
        summary = audit_summary(self.store)
        self.assertEqual((summary["chain_count"], summary["chain_problem"]), (2, ""))
        self.assertEqual(summary["events"][0]["action"], "company.created")

    def test_reconciled_flag_is_named_in_details(self):
        text, _ = audit_log.append_entry(None, fields(reconciled_touched=True))
        self.store.save_records(text)
        rows, problem = chain_rows(self.store)
        self.assertEqual(problem, "")
        self.assertIn("reconciled split touched", rows[0]["details"])

    def test_tampered_chain_reports_a_problem_and_no_entries(self):
        text, _ = audit_log.append_entry(None, fields())
        self.store.save_records(text)
        raw = json.loads(self.store.load_records())
        raw["audit"][0]["reason"] = "Edited on disk"
        forged = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        connection = sqlite3.connect(self.path)
        connection.execute("UPDATE records SET body=?, body_hash=? WHERE singleton=1",
                           (forged, hashlib.sha256(forged.encode("utf-8")).hexdigest()))
        connection.commit()
        connection.close()
        rows, problem = chain_rows(self.store)
        self.assertEqual(rows, [])
        self.assertIn("Audit history could not be read", problem)
        summary = audit_summary(self.store)
        self.assertEqual(summary["chain"], [])
        self.assertTrue(summary["chain_problem"])
        # Database events live in their own table, so they still show when only the records chain is bad.
        self.assertEqual([e["action"] for e in summary["events"]], ["company.created"])
        self.assertEqual(summary["events_problem"], "")

    def test_unreadable_company_file_never_raises(self):
        summary = audit_summary(CompanyStore(Path(self.folder.name) / "missing.aera"))
        self.assertEqual(summary["events"], [])
        self.assertEqual(summary["chain"], [])
        self.assertTrue(summary["events_problem"])
        self.assertTrue(summary["chain_problem"])


if __name__ == "__main__":
    unittest.main()
