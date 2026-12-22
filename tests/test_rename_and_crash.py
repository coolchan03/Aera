"""Renaming a company, and a process killed during a write leaving the old state whole."""
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from aera.storage import CompanyFormatError, CompanyStore

ROOT = Path(__file__).resolve().parents[1]
META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Before"}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "c.aera"
        CompanyStore.create(self.path, dict(META), b"book")


class RenameTests(Base):
    def test_renaming_keeps_the_identity_and_book_and_is_audited(self):
        CompanyStore(self.path).rename("  After Co ", actor="tester")
        state = CompanyStore(self.path).read()
        self.assertEqual((state.metadata["name"], state.metadata["company_id"], state.native_payload),
                         ("After Co", META["company_id"], b"book"))
        self.assertEqual(CompanyStore(self.path).audit_events()[-1]["action"], "company.renamed")

    def test_an_empty_or_huge_name_is_refused(self):
        for name in ("", "   ", "x" * 201):
            with self.assertRaises((ValueError, CompanyFormatError)):
                CompanyStore(self.path).rename(name, actor="tester")
        self.assertEqual(CompanyStore(self.path).read().metadata["name"], "Before")


class CrashTests(Base):
    def test_a_process_killed_before_commit_leaves_the_old_state_whole(self):
        script = textwrap.dedent('''
            import os, sys
            from aera import storage
            storage._now = lambda: os._exit(9)  # dies after the update, before the commit
            storage.CompanyStore(sys.argv[1]).rename("Half written", actor="tester")
        ''')
        before = CompanyStore(self.path).read()
        done = subprocess.run([sys.executable, "-c", script, str(self.path)], env={"PYTHONPATH": str(ROOT / "src"),
                              **{k: v for k, v in __import__("os").environ.items() if k != "PYTHONPATH"}})
        self.assertEqual(done.returncode, 9)
        after = CompanyStore(self.path).read()
        self.assertEqual((after.metadata, after.generation, after.native_payload),
                         (before.metadata, before.generation, before.native_payload))


class RenameScreenTests(unittest.TestCase):
    def test_the_desktop_renames_the_open_company(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from aera.ui import sample_company
        from aera.ui.shell import MainWindow
        from tests.test_chart_accounts_controlled import ControlledLedgerEngine
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        window = MainWindow(Path(folder.name) / "config", engine=ControlledLedgerEngine())
        self.addCleanup(window.close)
        window.workspace = sample_company.create(Path(folder.name) / "T.aera", ControlledLedgerEngine())
        window.rename_company("New Name")
        self.assertEqual(window.workspace.name, "New Name")
        self.assertIn("New Name", window.windowTitle())
        window.rename_company("   ")
        self.assertEqual(window.workspace.name, "New Name")
