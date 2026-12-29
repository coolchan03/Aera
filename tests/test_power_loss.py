"""Power-loss style fault injection for migration, backup and restore.

Each scenario kills a real child process at a chosen step (not a mock return): before a replace, after
a replace but before the directory sync, and before a manifest is written. The authoritative company
file must be either its whole old state or its whole new state, never a torn mix. These are process
kills and injected failures; real hardware power-cut testing remains a hardware-only check.
"""
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest

from aera.backup import backup_company, restore_backup, verify_backup, BackupError
from aera.migrations import open_company
from aera.storage import CompanyStore, FORMAT_VERSION

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "upgrade" / "company-v1.0.0-pre4.gz"
COMPANY = "11111111-1111-4111-8111-111111111111"
META = {"company_id": COMPANY, "name": "Synthetic power-loss test", "currency": "USD"}
WHEN = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


def _die(arguments, body):
    script = "import os, sys\n" + textwrap.dedent(body)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    return subprocess.run([sys.executable, "-c", script, *map(str, arguments)], env=env,
                          capture_output=True, text=True)


class PowerLossTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="power-loss-")
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def make_legacy_format_1(self):
        path = self.folder / "Legacy.aera"
        store = CompanyStore.create(path, META, b"SYNTHETIC-LEGACY-BYTES")
        store.save_records('{"schema_version":1,"collections":{"case":"legacy"}}')
        connection = sqlite3.connect(path, isolation_level=None)
        connection.execute("DROP TABLE retired_draft_ids")
        connection.execute("PRAGMA user_version=1")
        connection.close()
        return path

    def make_company(self, name="Live.aera"):
        path = self.folder / name
        store = CompanyStore.create(path, META, b"SYNTHETIC-LIVE-BYTES")
        store.save_records('{"schema_version":1,"collections":{"case":"live"}}')
        return path

    def test_migration_killed_before_replace_keeps_original_whole_and_retry_succeeds(self):
        path = self.make_legacy_format_1()
        before = path.read_bytes()
        done = _die([path], '''
            from aera import migrations
            migrations.os.replace = lambda *args, **kwargs: os._exit(9)
            migrations.open_company(sys.argv[1])
        ''')
        self.assertEqual(done.returncode, 9, done.stderr)
        self.assertEqual(path.read_bytes(), before)
        raw = sqlite3.connect(path)
        self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], 1)
        raw.close()
        # A stale hidden staged file may remain after a hard kill. It is not authoritative and a
        # later normal open upgrades the untouched original.
        opened = open_company(path)
        raw = sqlite3.connect(path)
        self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], FORMAT_VERSION)
        raw.close()
        self.assertEqual(opened.read().native_payload, b"SYNTHETIC-LEGACY-BYTES")
        self.assertIn("legacy", opened.load_records())

    def test_migration_killed_after_replace_leaves_complete_new_format(self):
        path = self.make_legacy_format_1()
        done = _die([path], '''
            from aera import migrations
            migrations._fsync_dir = lambda *args, **kwargs: os._exit(9)
            migrations.open_company(sys.argv[1])
        ''')
        self.assertEqual(done.returncode, 9, done.stderr)
        raw = sqlite3.connect(path)
        self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], FORMAT_VERSION)
        raw.close()
        store = open_company(path)
        self.assertEqual(store.read().native_payload, b"SYNTHETIC-LEGACY-BYTES")
        self.assertIn("legacy", store.load_records())

    def test_real_pre4_fixture_opens_unchanged(self):
        path = self.folder / "Pre4.aera"
        original = gzip.decompress(FIXTURE.read_bytes())
        path.write_bytes(original)
        opened = open_company(path)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(opened.read().metadata["company_id"], "36408b15-e37a-408c-b48c-dd7bf289f943")

    def test_backup_killed_before_manifest_leaves_source_and_retry_works(self):
        path = self.make_company()
        before = path.read_bytes()
        root = self.folder / "backups"
        done = _die([path, root], '''
            from aera import backup
            backup._write_manifest = lambda *args, **kwargs: os._exit(9)
            backup.backup_company(sys.argv[1], sys.argv[2], now=__import__("datetime").datetime(
                2026, 12, 28, 12, 0, tzinfo=__import__("datetime").timezone.utc))
        ''')
        self.assertEqual(done.returncode, 9, done.stderr)
        self.assertEqual(path.read_bytes(), before)
        folders = list(root.iterdir())
        self.assertEqual(len(folders), 1)
        with self.assertRaisesRegex(BackupError, "manifest is missing"):
            verify_backup(folders[0])
        # The incomplete folder is ignored and a later backup builds a fresh verified copy.
        later = backup_company(path, root, now=datetime(2026, 12, 28, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(later["company_id"], COMPANY)
        restored = self.folder / "restored" / "Live.aera"
        restored.parent.mkdir()
        restore_backup(later["folder"], restored)
        self.assertEqual(restored.read_bytes(), (Path(later["folder"]) / "Live.aera").read_bytes())

    def test_restore_killed_before_replace_keeps_existing_target_and_retry_succeeds(self):
        source = self.make_company()
        folder = Path(backup_company(source, self.folder / "backups", now=WHEN)["folder"])
        target = self.folder / "target" / "Target.aera"
        target.parent.mkdir()
        other_meta = {**META, "company_id": "22222222-2222-4222-8222-222222222222"}
        CompanyStore.create(target, other_meta, b"SYNTHETIC-OTHER")
        before = target.read_bytes()
        done = _die([folder, target], '''
            from aera import backup
            backup.os.replace = lambda *args, **kwargs: os._exit(9)
            backup.restore_backup(sys.argv[1], sys.argv[2], confirm_overwrite=True)
        ''')
        self.assertEqual(done.returncode, 9, done.stderr)
        self.assertEqual(target.read_bytes(), before)
        restored = restore_backup(folder, target, confirm_overwrite=True)
        self.assertEqual(restored["company_id"], COMPANY)
        self.assertEqual(CompanyStore(target).read().native_payload, b"SYNTHETIC-LIVE-BYTES")

    def test_restore_killed_after_replace_leaves_complete_restored_file(self):
        source = self.make_company()
        folder = Path(backup_company(source, self.folder / "backups", now=WHEN)["folder"])
        target = self.folder / "target" / "Target.aera"
        target.parent.mkdir()
        other_meta = {**META, "company_id": "22222222-2222-4222-8222-222222222222"}
        CompanyStore.create(target, other_meta, b"SYNTHETIC-OTHER")
        done = _die([folder, target], '''
            from aera import backup
            backup._fsync_dir = lambda *args, **kwargs: os._exit(9)
            backup.restore_backup(sys.argv[1], sys.argv[2], confirm_overwrite=True)
        ''')
        self.assertEqual(done.returncode, 9, done.stderr)
        self.assertEqual(CompanyStore(target).read().metadata["company_id"], COMPANY)
        self.assertEqual(CompanyStore(target).read().native_payload, b"SYNTHETIC-LIVE-BYTES")
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(),
                         hashlib.sha256((folder / "Live.aera").read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
