from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from aera.backups import BackupManager
from aera.storage import CompanyStore

META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Backup fixture"}
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


class BackupTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="backups-", dir=root)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "Company.aera"
        self.store = CompanyStore.create(self.path, META, b"opaque native fixture")
        self.manager = BackupManager(self.path)

    def test_backups_are_hidden_beside_the_company(self):
        made = self.manager.create(T0)
        self.assertEqual(made.parent.parent.name, ".aera-backups")
        self.assertTrue(made.parent.parent.name.startswith("."))

    def test_autosave_respects_interval(self):
        self.assertIsNotNone(self.manager.autosave_tick(T0))
        self.assertIsNone(self.manager.autosave_tick(T0 + timedelta(minutes=30)))
        self.assertIsNotNone(self.manager.autosave_tick(T0 + timedelta(hours=1)))

    def test_retention_keeps_newest_and_one_copy_from_each_of_four_days(self):
        now = T0
        for hours in range(0, 24 * 7, 3):  # a backup every three hours for a week
            now = T0 + timedelta(hours=hours)
            self.manager.autosave_tick(now)
            self.assertLessEqual(len(self.manager.backups()), 5)
        copies = self.manager.backups()
        self.assertEqual(len(copies), 5)
        self.assertEqual(copies[0][0], now)
        days = sorted({(now.date() - created.date()).days for created, _ in copies})
        self.assertEqual(days, [0, 1, 2, 3, 4])

    def test_restore_makes_a_new_file_and_never_overwrites(self):
        self.store.put_record("rule", "r1", {"keep": True}, expected_revision=0, actor="t")
        made = self.manager.create(T0)
        self.store.put_record("rule", "r1", {"keep": False}, expected_revision=1, actor="t")
        restored = self.manager.restore(made, Path(self.tmp.name) / "Restored.aera")
        self.assertEqual(CompanyStore(restored).get_record("rule", "r1")["payload"], {"keep": True})
        with self.assertRaises(FileExistsError):
            self.manager.restore(made, self.path)
        self.assertEqual(self.store.get_record("rule", "r1")["payload"], {"keep": False})

    def test_settings_are_validated(self):
        with self.assertRaises(ValueError):
            BackupManager(Path(self.tmp.name) / "x.sqlite")
        with self.assertRaises(ValueError):
            BackupManager(self.path, keep_recent=0)
        with self.assertRaises(ValueError):
            self.manager.create(datetime(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
