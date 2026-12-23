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

from aera import list_status, party_book, upgrade_copy
from aera.backup import restore_backup
from aera.migrations import open_company
from aera.records_store import RecordsError, decode_records
from aera.storage import CompanyStore

FIXTURE = Path(__file__).parent / "fixtures" / "upgrade" / "company-v1.0.0-pre4.gz"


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
