import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from PySide6.QtWidgets import QApplication, QPushButton

from aera import email_send
from aera.email_send import EmailSettings
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.receivables_pages import PartiesPage
from aera.ui.settings_page import SettingsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, settings, password, message):
        self.calls.append((settings, password, message))


class EmailUiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def _workspace(self, email=""):
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
        workspace = services.open_company(path)
        party_id = services.save_party(workspace, {
            "kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": email, "phone": "", "default_terms": "Net 30"})["id"]
        services.create_document(workspace, "AR", party_id, "125.00", "2026-01-05")
        return workspace, party_id

    def test_settings_page_saves_email_settings_to_config_folder(self):
        self.win.open_settings_page()
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, SettingsPage)
        page.email_host.setText("smtp.example.test")
        page.email_port.setText("2525")
        page.email_security.setCurrentText("ssl")
        page.email_username.setText("synthetic-user")
        page.email_sender.setText("billing@example.test")
        page.save()
        self.assertIn("Settings saved.", page.notice.text())
        self.assertIn("Email settings saved.", page.notice.text())
        saved = email_send.load_email_settings(self.config)
        self.assertEqual(saved, EmailSettings(host="smtp.example.test", port=2525, security="ssl",
                                              username="synthetic-user", sender="billing@example.test"))
        raw = (self.config / "email.json").read_text(encoding="utf-8")
        self.assertNotIn("password", raw.lower())

    def test_settings_page_without_email_fields_writes_no_email_file(self):
        self.win.open_settings_page()
        page = self.win.tabs.currentWidget()
        page.theme.setCurrentText("dark")
        page.save()
        self.assertIn("Settings saved.", page.notice.text())
        self.assertFalse((self.config / "email.json").exists())

    def test_settings_page_bad_email_settings_keep_general_settings(self):
        self.win.open_settings_page()
        page = self.win.tabs.currentWidget()
        page.theme.setCurrentText("dark")
        page.email_host.setText("smtp.example.test")
        page.email_sender.setText("not-an-email")
        page.save()
        self.assertIn("Settings saved.", page.notice.text())
        self.assertIn("Email settings were not saved", page.notice.text())
        self.assertFalse((self.config / "email.json").exists())
        self.assertEqual(self.win.settings.theme, "dark")

    def test_settings_page_password_field_goes_to_password_saver_not_email_json(self):
        self.win.open_settings_page()
        page = self.win.tabs.currentWidget()
        page.email_host.setText("smtp.example.test")
        page.email_sender.setText("billing@example.test")
        page.email_username.setText("synthetic-user")
        page.email_password.setText("synthetic-secret")
        with mock.patch.object(email_send, "save_password", return_value=None) as save:
            page.save()
        save.assert_called_once_with(self.config, "synthetic-secret")
        self.assertEqual(page.email_password.text(), "")
        self.assertIn("Password saved on this computer", page.email_notice.text())
        raw = (self.config / "email.json").read_text(encoding="utf-8")
        self.assertNotIn("synthetic-secret", raw)

    def test_history_email_without_config_folder_is_refused(self):
        workspace, party_id = self._workspace(email="customer@example.test")
        from aera.ui.receivables_pages import HistoryPage
        history = HistoryPage(workspace, party_id)
        self.assertIsNone(history.do_email_document("INV-0001"))
        self.assertIn("Email settings folder is not available", history.email_notice.text())
        self.assertIsNone(history.do_email_statement(party_id))
        self.assertIn("Email settings folder is not available", history.email_notice.text())

    def test_history_email_without_party_email_is_refused(self):
        workspace, party_id = self._workspace(email="")
        email_send.save_email_settings(self.config, EmailSettings(host="smtp.example.test", username="",
                                                                  sender="billing@example.test"))
        from aera.ui.receivables_pages import HistoryPage
        history = HistoryPage(workspace, party_id, self.config)
        transport = FakeTransport()
        self.assertIsNone(history.do_email_document("INV-0001", transport=transport))
        self.assertIn("email address", history.email_notice.text())
        self.assertEqual(transport.calls, [])

    def test_history_emails_document_and_statement(self):
        workspace, party_id = self._workspace(email="customer@example.test")
        email_send.save_email_settings(self.config, EmailSettings(host="smtp.example.test", username="",
                                                                  sender="billing@example.test"))
        from aera.ui.receivables_pages import HistoryPage
        history = HistoryPage(workspace, party_id, self.config)
        transport = FakeTransport()
        result = history.do_email_document("INV-0001", transport=transport)
        self.assertEqual(result["to"], "customer@example.test")
        self.assertEqual(history.email_notice.text(), "Emailed INV-0001 to customer@example.test.")
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(list(transport.calls[0][2].iter_attachments())[0].get_filename(), "INV-0001.pdf")
        statement = history.do_email_statement(party_id, transport=transport)
        self.assertEqual(statement["to"], "customer@example.test")
        self.assertIn("Emailed statement to customer@example.test.", history.email_notice.text())
        self.assertEqual(len(transport.calls), 2)

    def test_parties_page_history_receives_the_config_folder(self):
        workspace, _party_id = self._workspace(email="customer@example.test")
        self.win._open(workspace)
        self.win.open_page("parties")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, PartiesPage)
        page.table.selectRow(0)
        page.open_history()
        from aera.ui.receivables_pages import HistoryPage
        history = self.win.tabs.currentWidget()
        self.assertIsInstance(history, HistoryPage)
        self.assertEqual(history.config_folder, self.config)
        buttons = [b.text() for b in history.findChildren(QPushButton)]
        self.assertIn("Email document...", buttons)
        self.assertIn("Email statement...", buttons)


if __name__ == "__main__":
    unittest.main()
