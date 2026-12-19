import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera import audit_log
from aera.storage import CompanyStore
from aera.ui.audit_page import AuditPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
TX = "ab" * 16
ACCOUNT = "cd" * 16
SNAPSHOT = {"posted_on": "2026-11-30", "description": "Synthetic receipt",
            "splits": [{"account_id": ACCOUNT, "value": "125.25", "memo": ""}]}


def _audit_fields():
    return {"actor": "synthetic-test", "command_id": str(uuid4()), "action": "edit", "transaction_id": TX,
            "before": SNAPSHOT, "after": SNAPSHOT, "reason": "Synthetic correction", "reconciled_touched": False}


class AuditPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="audit-page-")
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _company_with_chain(self, tamper=False):
        company_id = str(uuid4())
        path = Path(self.folder.name) / "Synthetic audit.aera"
        store = CompanyStore.create(path, {"company_id": company_id, "name": "Synthetic"}, b"native-bytes")
        text, _ = audit_log.append_entry(None, _audit_fields())
        store.save_records(text)
        if tamper:
            raw = json.loads(store.load_records())
            raw["audit"][0]["reason"] = "Edited on disk"
            forged = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            connection = sqlite3.connect(path)
            connection.execute("UPDATE records SET body=?, body_hash=? WHERE singleton=1",
                               (forged, hashlib.sha256(forged.encode("utf-8")).hexdigest()))
            connection.commit()
            connection.close()
        from aera.ui import services
        self.win._open(services.open_company(path, None))
        return path

    def test_no_company_open_shows_message(self):
        page = AuditPage(self.win)
        self.assertEqual(page.events_table.rowCount(), 0)
        self.assertEqual(page.chain_table.rowCount(), 0)
        self.assertTrue(page.chain_table.isHidden())
        self.assertEqual(page.chain_status.text(), "No company is open.")
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_export(Path(self.folder.name) / "events.csv"))
        self.assertIn("Nothing was exported", page.notice.text())

    def test_demo_company_is_labelled_and_has_creation_event(self):
        self.win.load_demo_company()
        page = AuditPage(self.win)
        self.assertTrue(page.status.text().startswith("[DEMO]"))
        self.assertGreaterEqual(page.events_table.rowCount(), 1)
        actions = [page.events_table.item(row, 1).text() for row in range(page.events_table.rowCount())]
        self.assertIn("company.created", actions)
        self.assertIn("journal.posted", actions)
        created_row = actions.index("company.created")
        self.assertEqual(page.events_table.item(created_row, 2).text(), "company-setup")
        self.assertEqual(page.chain_status.text(), "Chain verified: 0 entries.")
        self.assertTrue(page.chain_table.isHidden())
        self.assertEqual(page.notice.text(), "")

    def test_verified_chain_is_listed_and_csv_exported(self):
        self._company_with_chain()
        page = AuditPage(self.win)
        self.assertFalse(page.status.text().startswith("[DEMO]"))
        self.assertEqual(page.chain_status.text(), "Chain verified: 1 entries.")
        self.assertFalse(page.chain_table.isHidden())
        self.assertEqual(page.chain_table.rowCount(), 1)
        self.assertEqual(page.chain_table.item(0, 0).text(), "1")
        self.assertEqual(page.chain_table.item(0, 2).text(), "edit")
        self.assertIn("Synthetic correction", page.chain_table.item(0, 4).text())
        self.assertGreaterEqual(page.events_table.rowCount(), 1)
        self.assertEqual(page.events_table.item(0, 1).text(), "company.created")
        target = Path(self.folder.name) / "events.csv"
        self.assertEqual(page.do_export(target), target)
        text = target.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("when,action,actor,generation,details\n"))
        self.assertIn("company.created", text)
        self.assertIn("Audit log exported to events.csv", page.notice.text())
        # Refusal on an unwritable target: a folder path.
        folder = Path(self.folder.name) / "a-folder"
        folder.mkdir()
        self.assertIsNone(page.do_export(folder))
        self.assertIn("Audit log not exported", page.notice.text())

    def test_tampered_chain_is_reported_and_events_still_show(self):
        self._company_with_chain(tamper=True)
        page = AuditPage(self.win)
        self.assertTrue(page.chain_status.text().startswith("Chain not available:"))
        self.assertEqual(page.chain_table.rowCount(), 0)
        self.assertTrue(page.chain_table.isHidden())
        self.assertGreaterEqual(page.events_table.rowCount(), 1)
        self.assertEqual(page.notice.text(), "")


if __name__ == "__main__":
    unittest.main()
