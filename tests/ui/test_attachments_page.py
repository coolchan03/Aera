import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication

from aera.ui import services
from aera.ui.attachments_page import AttachmentsPage, STATUS, NONE
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class AttachmentsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_page_states_attachments_are_stored_in_company_file(self):
        self.win.open_page("attachments")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, AttachmentsPage)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("saved in the company file", page.status.text())

    def test_demo_transactions_show_none_until_attached_and_labelled_demo(self):
        self.win.load_demo_company()
        self.win.open_page("attachments")
        page = self.win.tabs.currentWidget()
        self.assertTrue(page.status.text().startswith("[DEMO]"))
        self.assertGreater(page.table.rowCount(), 0)
        for row in range(page.table.rowCount()):
            self.assertEqual(page.table.item(row, 3).text(), NONE)

    def test_add_attachment_from_file_and_list_count(self):
        self.win.load_demo_company()
        source = Path(self.folder.name) / "receipt.txt"
        source.write_bytes(b"synthetic receipt content")
        self.win.open_page("attachments")
        page = self.win.tabs.currentWidget()
        page.table.setCurrentCell(0, 0)
        with mock.patch("aera.ui.attachments_page.QFileDialog.getOpenFileName", return_value=(str(source), "")):
            page.add_attachment()
        self.assertEqual(page.table.item(0, 3).text(), "1 attached")
        command_id = page.table.item(0, 2).text()
        items = services.list_attachments(self.win.workspace, command_id)
        self.assertEqual(items[0]["file_name"], "receipt.txt")
        _record, data = services.read_attachment(self.win.workspace, items[0]["attachment_id"])
        self.assertEqual(data, b"synthetic receipt content")

    def test_delete_attachment_removes_it(self):
        self.win.load_demo_company()
        command_id = services.read_postings_for(self.win.workspace)[0]["command_id"]
        record = services.add_attachment(self.win.workspace, command_id, "note.txt", b"synthetic note")
        self.win.open_page("attachments")
        page = self.win.tabs.currentWidget()
        page.table.setCurrentCell(0, 0)
        label = f"{record['attachment_id']}: note.txt"
        with mock.patch("aera.ui.attachments_page.QInputDialog.getItem", return_value=(label, True)):
            page.delete_attachment()
        self.assertEqual(page.table.item(0, 3).text(), NONE)


if __name__ == "__main__":
    unittest.main()
