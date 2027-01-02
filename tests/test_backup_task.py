"""Backups while Aera is closed: the daily system job and what it runs. The scheduler itself is faked."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from aera import backup_task
from aera.backup_schedule import save_schedule
from aera.storage import CompanyStore
from aera.ui import services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class FakeScheduler:
    def __init__(self):
        self.calls, self.crontab = [], "MAILTO=me\n"

    def __call__(self, args, input=None, capture_output=True, text=True):
        self.calls.append((args, input))
        if args[:2] == ["crontab", "-l"]:
            return SimpleNamespace(returncode=0, stdout=self.crontab, stderr="")
        if args[:2] == ["crontab", "-"]:
            self.crontab = input
        return SimpleNamespace(returncode=0, stdout="", stderr="")


class BackupTaskTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "books").mkdir()
        (self.root / "outside").mkdir()
        self.ws = services.create_company(self.root / "books" / "A.aera", "A", ControlledLedgerEngine())
        self.config = self.root / "config"

    def test_the_crontab_line_is_added_once_and_removed(self):
        fake = FakeScheduler()
        backup_task.install(self.config, self.ws.path, 3, run=fake, system="Linux")
        backup_task.install(self.config, self.ws.path, 4, run=fake, system="Linux")
        lines = fake.crontab.splitlines()
        self.assertEqual(lines[0], "MAILTO=me")
        self.assertEqual(sum(backup_task.MARKER in l for l in lines), 1)
        self.assertTrue(lines[1].startswith("0 4 * * * ") and "run-backups --list" in lines[1])
        self.assertEqual(backup_task.listed(self.config), [str(self.ws.path.resolve())])
        backup_task.remove(self.config, self.ws.path, run=fake, system="Linux")
        self.assertEqual(fake.crontab, "MAILTO=me\n")

    def test_windows_uses_task_scheduler(self):
        fake = FakeScheduler()
        backup_task.install(self.config, self.ws.path, 2, run=fake, system="Windows")
        args = fake.calls[-1][0]
        self.assertEqual(args[:8], ["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", "02:00", "/TN"])
        self.assertEqual(args[8], backup_task.TASK_NAME)
        backup_task.remove(self.config, run=fake, system="Windows")
        self.assertEqual(fake.calls[-1][0][:2], ["schtasks", "/Delete"])
        with self.assertRaisesRegex(backup_task.TaskError, "0 to 23"):
            backup_task.install(self.config, self.ws.path, 24, run=fake, system="Windows")

    def test_the_job_backs_up_what_is_due_and_reports_the_rest(self):
        save_schedule(CompanyStore(self.ws.path), str(self.root / "outside"), keep=3, interval_days=7)
        backup_task._save(self.config, [str(self.ws.path), str(self.root / "gone.aera")], 2)
        first = backup_task.run_listed(backup_task.companies_file(self.config))
        self.assertEqual([(r["ran"], r["reason"]) for r in first], [(True, ""), (False, "the file is not there")])
        again = backup_task.run_listed(backup_task.companies_file(self.config),
                                       now=datetime.now(timezone.utc))
        self.assertEqual(again[0]["ran"], False)  # not due again for seven days
        self.assertEqual(len([p for p in (self.root / "outside").rglob("*") if p.is_dir()]) >= 1, True)

    def test_the_desktop_button_needs_a_schedule(self):
        from PySide6.QtWidgets import QApplication
        from aera.ui.backup_page import BackupPage
        from aera.ui.shell import MainWindow
        QApplication.instance() or QApplication([])
        window = MainWindow(self.config)
        self.addCleanup(window.deleteLater)
        window.workspace = self.ws
        page = BackupPage(window)
        fake = FakeScheduler()
        self.assertIsNone(page.closed_requested(True, 2, run=fake))
        self.assertIn("backup schedule", page.notice.text())
        save_schedule(CompanyStore(self.ws.path), str(self.root / "outside"))
        self.assertTrue(page.closed_requested(True, 2, run=fake))
        self.assertIn("even when Aera is closed", page.notice.text())
        self.assertFalse(page.closed_requested(False, run=fake))
        self.assertEqual(json.loads(backup_task.companies_file(self.config).read_text())["companies"], [])


if __name__ == "__main__":
    unittest.main()
