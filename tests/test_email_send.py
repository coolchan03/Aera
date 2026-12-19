"""Email sending for invoices, bills and statements: SMTP settings in the user config folder,
password from environment or protected store (never email.json), injectable transport."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aera import email_send, party_book, secret_store
from aera.email_send import EmailError, EmailSettings
from aera.storage import CompanyStore


def _fake_protect(data):
    return b"X" + bytes(b ^ 0x5A for b in data)


def _fake_unprotect(data):
    return bytes(b ^ 0x5A for b in data[1:])


class FakeTransport:
    """Captures what send_email hands to the transport."""

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, settings, password, message):
        self.calls.append((settings, password, message))
        if self.error is not None:
            raise self.error


def _settings(**changes):
    base = {"host": "smtp.example.test", "port": 587, "security": "starttls",
            "username": "synthetic-user", "sender": "billing@example.test"}
    base.update(changes)
    return EmailSettings(**base)


class EmailSettingsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"

    def test_missing_file_gives_defaults_and_save_load_round_trip(self):
        self.assertEqual(email_send.load_email_settings(self.config), EmailSettings())
        saved = _settings()
        path = email_send.save_email_settings(self.config, saved)
        self.assertEqual(path.name, "email.json")
        self.assertEqual(email_send.load_email_settings(self.config), saved)
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn("password", raw.lower())

    def test_invalid_settings_are_refused(self):
        for bad in (_settings(host=""), _settings(host="bad host"), _settings(port=0), _settings(port=70000),
                    _settings(security="plain"), _settings(sender=""), _settings(sender="not-an-email")):
            with self.assertRaises(EmailError):
                email_send.save_email_settings(self.config, bad)
        self.assertFalse((self.config / "email.json").exists())

    def test_damaged_file_is_refused(self):
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "email.json").write_text(json.dumps({"host": "x", "password": "nope"}))
        with self.assertRaises(EmailError):
            email_send.load_email_settings(self.config)
        (self.config / "email.json").write_text("not json")
        with self.assertRaises(EmailError):
            email_send.load_email_settings(self.config)

    def test_environment_password_is_used_first(self):
        email_send.save_password(self.config, "saved-secret", protect=_fake_protect)
        self.assertEqual(email_send.smtp_password(self.config, environ={"AERA_SMTP_PASSWORD": "env-secret"}),
                         "env-secret")
        if os.name != "nt":
            # The protected file was written with a fake protector; the real loader refuses it here.
            with self.assertRaises(EmailError) as cm:
                email_send.smtp_password(self.config, environ={})
            self.assertIn("AERA_SMTP_PASSWORD", str(cm.exception))
            self.assertNotIn("saved-secret", str(cm.exception))

    def test_saving_password_is_windows_only_by_default(self):
        self.assertEqual(secret_store.supported(), os.name == "nt")
        if os.name != "nt":
            with self.assertRaises(EmailError) as cm:
                email_send.save_password(self.config, "synthetic-secret")
            self.assertIn("AERA_SMTP_PASSWORD", str(cm.exception))
            self.assertNotIn("synthetic-secret", str(cm.exception))
            self.assertFalse((self.config / "smtp-password.secret").exists())

    def test_saved_password_file_has_no_plain_text(self):
        path = email_send.save_password(self.config, "synthetic-secret", protect=_fake_protect)
        self.assertNotIn(b"synthetic-secret", path.read_bytes())
        self.assertEqual(secret_store.load_secret(self.config, email_send.PASSWORD_NAME,
                                                  unprotect=_fake_unprotect), "synthetic-secret")


class SendEmailTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"

    def test_send_builds_message_with_pdf_attachment(self):
        transport = FakeTransport()
        result = email_send.send_email(
            self.config, _settings(), to="customer@example.test", subject="Invoice INV-0001 from Synthetic",
            body="Hello, attached.", attachments=[("INV-0001.pdf", b"%PDF-1.4 synthetic")],
            transport=transport, environ={"AERA_SMTP_PASSWORD": "env-secret"})
        self.assertEqual(result, {"to": "customer@example.test", "subject": "Invoice INV-0001 from Synthetic",
                                  "attachments": ["INV-0001.pdf"]})
        self.assertEqual(len(transport.calls), 1)
        settings, password, message = transport.calls[0]
        self.assertEqual(settings, _settings())
        self.assertEqual(password, "env-secret")
        self.assertEqual(message["To"], "customer@example.test")
        self.assertEqual(message["From"], "billing@example.test")
        self.assertEqual(message["Subject"], "Invoice INV-0001 from Synthetic")
        body = message.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Hello, attached.", body)
        attachments = list(message.iter_attachments())
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].get_filename(), "INV-0001.pdf")
        self.assertEqual(attachments[0].get_content_type(), "application/pdf")
        self.assertEqual(attachments[0].get_payload(decode=True), b"%PDF-1.4 synthetic")

    def test_recipient_and_attachment_refusals_send_nothing(self):
        transport = FakeTransport()
        with self.assertRaises(EmailError):
            email_send.send_email(self.config, _settings(), to="", subject="S", body="B",
                                  transport=transport, environ={})
        with self.assertRaises(EmailError):
            email_send.send_email(self.config, _settings(), to="bad-address", subject="S", body="B",
                                  transport=transport, environ={})
        with self.assertRaises(EmailError):
            email_send.send_email(self.config, _settings(), to="a@example.test", subject="S", body="B",
                                  attachments=[("x.pdf", b"")], transport=transport, environ={})
        with self.assertRaises(EmailError):
            email_send.send_email(self.config, _settings(), to="a@example.test", subject="S", body="B",
                                  attachments=[("../x.pdf", b"data")], transport=transport, environ={})
        self.assertEqual(transport.calls, [])

    def test_missing_settings_and_password_are_refused_before_sending(self):
        transport = FakeTransport()
        with self.assertRaises(EmailError):
            email_send.send_email(self.config, EmailSettings(), to="a@example.test", subject="S", body="B",
                                  transport=transport, environ={})
        with self.assertRaises(EmailError) as cm:
            email_send.send_email(self.config, _settings(), to="a@example.test", subject="S", body="B",
                                  transport=transport, environ={})
        self.assertIn("No SMTP password", str(cm.exception))
        self.assertEqual(transport.calls, [])
        # A server without a username needs no password.
        no_auth = _settings(username="")
        result = email_send.send_email(self.config, no_auth, to="a@example.test", subject="S", body="B",
                                       transport=transport, environ={})
        self.assertEqual(result["to"], "a@example.test")
        self.assertEqual(len(transport.calls), 1)

    def test_error_text_never_contains_the_password(self):
        secret = "synthetic-super-secret-value"
        transport = FakeTransport(error=RuntimeError(f"535 auth failed for {secret}"))
        with self.assertRaises(EmailError) as cm:
            email_send.send_email(self.config, _settings(), to="a@example.test", subject="S", body="B",
                                  transport=transport, environ={"AERA_SMTP_PASSWORD": secret})
        self.assertNotIn(secret, str(cm.exception))
        self.assertIn("***", str(cm.exception))
        self.assertIn("Email could not be sent", str(cm.exception))


class DocumentEmailTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(path, {"company_id": str(uuid4()), "name": "Synthetic Company"}, b"synthetic bytes")
        self.store = CompanyStore(path)
        email_send.save_email_settings(self.config, _settings(username=""))
        self.party_id = party_book.save_party(self.store, {
            "kind": "customer", "name": "Synthetic Customer", "address": "1 Test Way",
            "email": "customer@example.test", "phone": "", "default_terms": "Net 30"})["id"]
        party_book.create_document(self.store, "AR", self.party_id, "125.00", "2026-01-05",
                                   terms="Net 10", lines=[("Consulting", "125.00")])

    def test_document_email_attaches_the_invoice_pdf(self):
        transport = FakeTransport()
        result = email_send.email_document(self.config, self.store, "INV-0001", transport=transport, environ={})
        self.assertEqual(result["to"], "customer@example.test")
        self.assertIn("INV-0001", result["subject"])
        self.assertEqual(result["attachments"], ["INV-0001.pdf"])
        message = transport.calls[0][2]
        attachment = list(message.iter_attachments())[0]
        self.assertTrue(attachment.get_payload(decode=True).startswith(b"%PDF"))
        body = message.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Due date: 2026-01-15", body)
        self.assertIn("Synthetic Company", body)

    def test_statement_email_attaches_the_statement_pdf(self):
        transport = FakeTransport()
        result = email_send.email_statement(self.config, self.store, self.party_id, as_of="2026-01-31",
                                            transport=transport, environ={})
        self.assertEqual(result["to"], "customer@example.test")
        self.assertEqual(result["attachments"], ["statement-Synthetic-Customer.pdf"])
        attachment = list(transport.calls[0][2].iter_attachments())[0]
        self.assertTrue(attachment.get_payload(decode=True).startswith(b"%PDF"))

    def test_refusals(self):
        transport = FakeTransport()
        with self.assertRaises(EmailError):
            email_send.email_document(None, self.store, "INV-0001", transport=transport, environ={})
        with self.assertRaises(EmailError):
            email_send.email_document(self.config, self.store, "INV-9999", transport=transport, environ={})
        party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor", "address": "",
                                           "email": "", "phone": "", "default_terms": ""})
        vendor_id = party_book.list_parties(self.store)[1]["id"]
        with self.assertRaises(EmailError) as cm:
            email_send.email_statement(self.config, self.store, vendor_id, transport=transport, environ={})
        self.assertIn("email address", str(cm.exception))
        self.assertEqual(transport.calls, [])


if __name__ == "__main__":
    unittest.main()
