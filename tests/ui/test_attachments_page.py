import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.attachments_page import AttachmentsPage, NONE, STATUS
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class AttachmentsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def _open_page(self, window):
        window.open_page("attachments")
        return window.tabs.currentWidget()

    def test_status_says_attachments_are_saved_in_the_company_file(self):
        page = self._open_page(self.win)
        self.assertIsInstance(page, AttachmentsPage)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("saved inside this company file", page.status.text())
        self.assertIn("No company is open", page.notice.text())

    def test_demo_transactions_are_listed_and_labelled_demo(self):
        self.win.load_demo_company()
        page = self._open_page(self.win)
        self.assertTrue(page.status.text().startswith("[DEMO]"))
        self.assertGreater(page.table.rowCount(), 0)
        for row in range(page.table.rowCount()):
            self.assertEqual(page.table.item(row, 3).text(), NONE)

    def test_added_attachment_is_listed_persisted_and_can_be_saved_and_removed(self):
        self.win.load_demo_company()
        page = self._open_page(self.win)
        tx = page.table.item(0, 0).data(256)  # Qt.UserRole
        data = b"synthetic receipt bytes"
        meta = page.do_add(tx, "receipt.txt", data)
        self.assertIsNotNone(meta)
        self.assertIn("Attachment saved", page.notice.text())
        self.assertIn("receipt.txt", page.table.item(0, 3).text())
        tx_id = meta["attachment_id"]

        destination = Path(self.folder.name) / "saved-copy.txt"
        self.assertTrue(page.do_save(tx, tx_id, destination))
        self.assertEqual(destination.read_bytes(), data)

        reopened = MainWindow(self.config)
        self.addCleanup(reopened.close)
        reopened.load_demo_company()
        second = self._open_page(reopened)
        self.assertIn("receipt.txt", second.table.item(0, 3).text())

        self.assertIsNotNone(second.do_remove(tx, tx_id))
        self.assertEqual(second.table.item(0, 3).text(), NONE)

    def test_refusal_is_shown_and_nothing_is_saved(self):
        self.win.load_demo_company()
        page = self._open_page(self.win)
        tx = page.table.item(0, 0).data(256)
        self.assertIsNone(page.do_add(tx, "../escape.txt", b"data"))
        self.assertIn("not saved", page.notice.text())
        self.assertEqual(page.table.item(0, 3).text(), NONE)
        self.assertIsNone(page.do_add("no-such-transaction", "file.txt", b"data"))
        self.assertIn("not saved", page.notice.text())


if __name__ == "__main__":
    unittest.main()
