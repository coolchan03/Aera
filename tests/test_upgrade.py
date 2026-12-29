"""Upgrading from, and going back to, an earlier release.

The fixture was written by the source of release v1.0.0-pre4 with synthetic data.
"""
import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aera import encryption, list_status, party_book, upgrade_copy
from aera.backup import restore_backup, verify_backup
from aera.company_records import load_state, update_group
from aera.migrations import open_company
from aera.records_store import RecordsError, decode_records
from aera.storage import CompanyLocked, CompanyStore

FIXTURE = Path(__file__).parent / "fixtures" / "upgrade" / "company-v1.0.0-pre4.gz"
MULTIGROUP_FIXTURE = Path(__file__).parent / "fixtures" / "upgrade" / "company-v1.0.0-pre4-multigroup.gz"


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "Old.aera"
        self.original = gzip.decompress(FIXTURE.read_bytes())
        self.path.write_bytes(self.original)

    def test_the_previous_release_file_opens_with_its_records(self):
        documents = party_book.list_documents(open_company(self.path))
        self.assertEqual([(d["id"], d["balance"]) for d in documents], [("INV-0001", "125.50")])

    def test_the_copy_made_before_upgrading_is_the_way_back(self):
        made = upgrade_copy.copy_before_upgrade(self.path, self.folder / "backups")
        store = open_company(self.path)
        list_status.set_inactive(store, "parties", party_book.list_parties(store)[0]["id"])  # old Aera refuses this now
        self.assertNotEqual(self.path.read_bytes(), self.original)
        back = self.folder / "Back.aera"
        restore_backup(made["folder"], back)
        self.assertEqual(hashlib.sha256(back.read_bytes()).digest(), hashlib.sha256(self.original).digest())
        self.assertNotIn("list_status", json.loads(CompanyStore(back).load_records()))

    def test_one_copy_per_file_layout(self):
        root = self.folder / "backups"
        self.assertIsNotNone(upgrade_copy.copy_before_upgrade(self.path, root))
        self.assertIsNone(upgrade_copy.copy_before_upgrade(self.path, root))
        with patch.object(upgrade_copy, "SCHEMA_VERSION", 99):
            self.assertIsNotNone(upgrade_copy.copy_before_upgrade(self.path, root))

    def test_a_failed_copy_is_said_and_retried(self):
        blocked = self.folder / "blocked"
        blocked.write_text("a file where the folder should be")
        self.assertIn("could not back up", upgrade_copy.try_copy(self.path, blocked))
        blocked.unlink()
        self.assertIn("Backed up", upgrade_copy.try_copy(self.path, blocked))

    def test_records_from_a_newer_version_are_refused_in_plain_words(self):
        with self.assertRaisesRegex(RecordsError, "saved by a newer version of Aera"):
            decode_records('{"schema_version": 1, "from_the_future": {}}')

    def test_multigroup_pre4_fixture_from_the_release_source_keeps_every_group(self):
        # Generated with the src/aera package from release-notes commit 625c1362 (v1.0.0-pre4 era)
        # using that release's CompanyStore.create, encode_records and save_records. Synthetic data only.
        self.path.write_bytes(gzip.decompress(MULTIGROUP_FIXTURE.read_bytes()))
        before = self.path.read_bytes()
        store = open_company(self.path)
        # The pre4 envelope already used format 2 and records schema 1: opening changes no byte.
        self.assertEqual(self.path.read_bytes(), before)
        state = load_state(store)
        self.assertEqual(sorted(state), sorted([
            "adjustments", "arap_links", "bank_lines", "budgets", "chart", "collections",
            "deposit_corrections", "feeds", "import_mappings", "parties", "pay_runs", "payroll",
            "payroll_accounts", "postings", "receivables", "reconciliation", "snapshots", "templates"]))
        self.assertEqual(state["parties"][0]["name"], "Synthetic Customer")
        documents = sorted(state["receivables"].to_dict()["documents"], key=lambda d: d["id"])
        self.assertEqual([(d["id"], d["total"], d["payments"], d["credits"]) for d in documents], [
            ("BILL-0001", "80.00", [], []),
            ("INV-0001", "250.00", [["PAY-0001", "50.00", ""]], [["CR-0001", "25.00"]]),
        ])
        self.assertEqual(state["postings"][0]["description"], "Synthetic pre4 posting")
        self.assertEqual(state["bank_lines"].lines[0].provider_id, "bank-tx-1")
        self.assertEqual(state["reconciliation"].latest("bank-1").ending_balance, __import__("decimal").Decimal("1000.00"))
        self.assertEqual(state["budgets"].latest("2026 plan").lines[("rent", "2026-01")], __import__("decimal").Decimal("1200.00"))
        self.assertEqual(len(state["templates"].versions), 1)
        self.assertEqual(state["collections"], {"INV-0001": "reminded 2026-12-10"})
        self.assertEqual(state["payroll_accounts"]["wages"], "acct-wages")

    def test_pre4_multigroup_file_accepts_new_records_and_reopens_whole(self):
        self.path.write_bytes(gzip.decompress(MULTIGROUP_FIXTURE.read_bytes()))
        store = open_company(self.path)
        party_id = party_book.list_parties(store)[0]["id"]
        update_group(store, "list_status", dict, lambda current: ({**current, "parties": [party_id]}, None))
        reopened = open_company(self.path)
        state = load_state(reopened)
        self.assertEqual(state["list_status"]["parties"], [party_id])
        self.assertEqual(state["parties"][0]["name"], "Synthetic Customer")
        self.assertEqual(len(state["postings"]), 1)
        self.assertEqual(len(state["bank_lines"].lines), 1)
        self.assertEqual(len(state["receivables"].to_dict()["documents"]), 2)

    def test_current_encrypted_company_backs_up_and_restores_with_password(self):
        path = self.folder / "Locked.aera"
        meta = {"company_id": "bbbbbbbb-2222-4222-8222-222222222222", "name": "Synthetic encrypted upgrade",
                "currency": "USD"}
        store = CompanyStore.create(path, meta, b"SYNTHETIC-ENCRYPTED-OPAQUE-BYTES", password="synthetic-pass-1")
        store.save_records('{"schema_version":1,"collections":{"note":"encrypted synthetic"}}')
        made = upgrade_copy.copy_before_upgrade(path, self.folder / "backups")
        self.assertEqual(verify_backup(made["folder"], password="synthetic-pass-1")["company_id"],
                         meta["company_id"])
        target = self.folder / "Restored" / "Locked.aera"
        target.parent.mkdir()
        encryption.forget_key(path)
        result = restore_backup(made["folder"], target, password="synthetic-pass-1")
        self.assertEqual(result["company_id"], meta["company_id"])
        self.assertIsNone(encryption.key_for(target))
        with self.assertRaises(CompanyLocked):
            CompanyStore(target).read()
        encryption.unlock_company(target, "synthetic-pass-1")
        self.assertEqual(CompanyStore(target).read().native_payload, b"SYNTHETIC-ENCRYPTED-OPAQUE-BYTES")
        self.assertIn("encrypted synthetic", CompanyStore(target).load_records())
