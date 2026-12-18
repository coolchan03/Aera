import json
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera.ar_ap import ReceivablesBook
from aera.budgets import BudgetBook
from aera.controls import Line, approve_adjusting_entry, propose_adjusting_entry
from aera.definitions import DefinitionStore, ReportDefinition
from aera.feeds import Consent, Credential, sync_feed  # noqa: F401
from aera.reconciliation import ReconciliationHistory
from aera.records_store import RecordsError, SCHEMA_VERSION, decode_records, encode_records
from aera.snapshots import make_snapshot
from aera.storage import CompanyStore


def sample_records():
    history = ReconciliationHistory()
    history.record(account_id="bank-1", statement_date="2026-01-31", ending_balance=D("100.10"),
                   difference=D("0.00"), cleared_ids=("t1",))
    from dataclasses import replace
    saved_store, _ = DefinitionStore().save(ReportDefinition(
        name="Q1", kind="profit_and_loss", periods=({"label": "Q1", "start": "2026-01-01", "end": "2026-03-31"},),
        group_by="customer", formulas=({"label": "m", "expression": "a - b"},), row_names=("a", "b")),
        )
    store = DefinitionStore(tuple(replace(d, definition_id="def-q1") for d in saved_store.versions))
    budgets, _ = BudgetBook().save("plan", {("rent", "2026-01"): D("1000.00")}, created_by="alice", reason="board")
    snapshot = make_snapshot("def-1", 1, "h" * 64, 7, [["Sales", "500.00"]])
    proposal = propose_adjusting_entry("AJE-1", (Line("prepaid", D("-20.00")), Line("rent", D("20.00"))),
                                       "release prepaid", proposed_by="alice")
    proposal = approve_adjusting_entry(proposal, approver="bob")
    book = ReceivablesBook()
    book.create("AR", "INV-1", "cust-1", D("1000.00"), "2026-01-05")
    book.pay("INV-1", "PAY-1", D("300.00"))
    return {
        "reconciliation": history,
        "templates": store,
        "budgets": budgets,
        "snapshots": [snapshot],
        "feeds": {"known": {"p-1": "f" * 64}},
        "collections": {"INV-1": "reminded"},
        "adjustments": [proposal],
        "receivables": book,
    }


class RecordRoundTripTests(unittest.TestCase):
    def test_every_record_type_round_trips(self):
        text = encode_records(sample_records())
        restored = decode_records(text)
        self.assertEqual(restored["reconciliation"].to_dict(), sample_records()["reconciliation"].to_dict())
        self.assertEqual(restored["templates"].versions, sample_records()["templates"].versions)
        self.assertEqual(restored["budgets"].versions, sample_records()["budgets"].versions)
        self.assertEqual(restored["snapshots"], sample_records()["snapshots"])
        self.assertEqual(restored["feeds"], {"known": {"p-1": "f" * 64}})
        self.assertEqual(restored["collections"], {"INV-1": "reminded"})
        self.assertEqual(restored["adjustments"], sample_records()["adjustments"])
        self.assertEqual(restored["receivables"].to_dict(), sample_records()["receivables"].to_dict())

    def test_snapshot_verifies_after_round_trip(self):
        restored = decode_records(encode_records(sample_records()))
        self.assertTrue(restored["snapshots"][0].verify())

    def test_unknown_schema_version_is_rejected(self):
        data = json.loads(encode_records(sample_records()))
        data["schema_version"] = SCHEMA_VERSION + 1
        with self.assertRaises(RecordsError):
            decode_records(json.dumps(data))

    def test_unknown_top_level_key_is_rejected(self):
        data = json.loads(encode_records(sample_records()))
        data["secret_token"] = "x"
        with self.assertRaises(RecordsError):
            decode_records(json.dumps(data))

    def test_encoding_is_deterministic(self):
        self.assertEqual(encode_records(sample_records()), encode_records(sample_records()))


class CompanyStoreRecordsTests(unittest.TestCase):
    def test_records_survive_a_simulated_restart_with_identical_hashes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "synthetic.aera"
            CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
            store = CompanyStore(path)
            text = encode_records(sample_records())
            store.save_records(text)
            digest_before = store.records_hash()
            reopened = CompanyStore(path)  # new object, as after a restart
            self.assertEqual(reopened.load_records(), text)
            self.assertEqual(reopened.records_hash(), digest_before)
            self.assertEqual(decode_records(reopened.load_records())["collections"], {"INV-1": "reminded"})

    def test_missing_records_load_as_none(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "synthetic.aera"
            CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
            self.assertIsNone(CompanyStore(path).load_records())
