"""Backup and restore of synthetic .aera company files (controlled envelope, opaque payload)."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from aera.backup import BackupError, backup_company, restore_backup, verify_backup
from aera.storage import CompanyStore

COMPANY = "11111111-1111-4111-8111-111111111111"
META = {"company_id": COMPANY, "name": "Synthetic backup company", "currency": "USD",
        "fraction": 100, "template": "business", "fiscal_year_start_month": 1,
        "protection": "plaintext-development", "engine": "test-double-only"}
PAYLOAD = b"TEST-ONLY-OPAQUE-NATIVE-BYTES"
WHEN = datetime(2026, 12, 17, 12, 0, 0, 123456, tzinfo=timezone.utc)


class BackupRestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="backup-tests-")
        self.root = Path(self.tmp.name)
        self.company = self.root / "live" / "Synthetic.aera"
        self.company.parent.mkdir()
        self.store = CompanyStore.create(self.company, META, PAYLOAD)
        self.store.save_records('{"pay_runs": [], "note": "synthetic"}')

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_copies_file_byte_for_byte_and_records_with_manifest(self):
        result = backup_company(self.company, self.root / "backups", now=WHEN)
        folder = Path(result["folder"])
        self.assertEqual(folder.name, "Synthetic-20261217T120000123456Z")
        copy = folder / "Synthetic.aera"
        self.assertEqual(hashlib.sha256(copy.read_bytes()).hexdigest(),
                         hashlib.sha256(self.company.read_bytes()).hexdigest())
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["sha256"], result["sha256"])
        self.assertEqual(manifest["company_id"], COMPANY)
        self.assertEqual(manifest["records_hash"], self.store.records_hash())
        self.assertEqual(CompanyStore(copy).load_records(), '{"pay_runs": [], "note": "synthetic"}')

    def test_backup_never_reuses_an_existing_folder(self):
        backup_company(self.company, self.root / "backups", now=WHEN)
        with self.assertRaises(FileExistsError):
            backup_company(self.company, self.root / "backups", now=WHEN)

    def test_backup_refuses_missing_or_non_aera_source(self):
        with self.assertRaises(FileNotFoundError):
            backup_company(self.root / "missing.aera", self.root / "backups")
        other = self.root / "not-company.sqlite"
        other.write_bytes(b"x")
        with self.assertRaises(ValueError):
            backup_company(other, self.root / "backups")

    def test_intact_backup_verifies_and_restores_into_a_new_file(self):
        folder = Path(backup_company(self.company, self.root / "backups", now=WHEN)["folder"])
        target = self.root / "restored" / "Restored.aera"
        target.parent.mkdir()
        restored = restore_backup(folder, target)
        self.assertEqual(restored["payload_hash"], self.store.read().payload_hash)
        self.assertEqual(restored["company_id"], COMPANY)
        self.assertEqual(CompanyStore(target).load_records(), CompanyStore(self.company).load_records())
        self.assertEqual(verify_backup(folder)["company_id"], COMPANY)

    def test_corrupt_backup_is_refused_by_verify_and_restore(self):
        folder = Path(backup_company(self.company, self.root / "backups", now=WHEN)["folder"])
        copy = folder / "Synthetic.aera"
        data = bytearray(copy.read_bytes())
        data[-1] ^= 0xFF
        copy.write_bytes(bytes(data))
        with self.assertRaisesRegex(BackupError, "corrupt"):
            verify_backup(folder)
        target = self.root / "restored" / "Restored.aera"
        target.parent.mkdir()
        with self.assertRaises(BackupError):
            restore_backup(folder, target)
        self.assertFalse(target.exists())

    def test_backup_with_missing_manifest_is_refused(self):
        folder = Path(backup_company(self.company, self.root / "backups", now=WHEN)["folder"])
        (folder / "manifest.json").unlink()
        with self.assertRaisesRegex(BackupError, "manifest is missing"):
            restore_backup(folder, self.root / "Restored.aera")

    def test_restore_refuses_to_overwrite_without_confirm_and_leaves_bytes_unchanged(self):
        folder = Path(backup_company(self.company, self.root / "backups", now=WHEN)["folder"])
        live_before = self.company.read_bytes()
        with self.assertRaisesRegex(BackupError, "confirm_overwrite"):
            restore_backup(folder, self.company)
        self.assertEqual(self.company.read_bytes(), live_before)

    def test_cli_backup_and_restore_need_no_native_runtime(self):
        import contextlib
        import io
        from aera.cli import main
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["backup", str(self.company), str(self.root / "cli-backups")]), 0)
        folder = Path(json.loads(out.getvalue())["folder"])
        target = self.root / "cli-restored.aera"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["restore", str(folder), str(target)]), 0)
        self.assertTrue(target.is_file())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(main(["restore", str(folder), str(target)]), 2)
        self.assertIn("BackupError", err.getvalue())

    def test_restore_over_existing_file_replaces_it_only_with_confirm(self):
        folder = Path(backup_company(self.company, self.root / "backups", now=WHEN)["folder"])
        other = self.root / "other" / "Other.aera"
        other.parent.mkdir()
        CompanyStore.create(other, {**META, "company_id": "22222222-2222-4222-8222-222222222222"}, b"OTHER")
        restore_backup(folder, other, confirm_overwrite=True)
        self.assertEqual(CompanyStore(other).read().metadata["company_id"], COMPANY)


if __name__ == "__main__":
    unittest.main()
