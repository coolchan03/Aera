"""Encryption (ChaCha20-Poly1305) and users/roles tests. Synthetic data only."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aera import encryption, security
from aera.company import CompanyService
from aera.storage import CompanyFormatError, CompanyLocked, CompanyStore
from tests.test_company import WorkflowOnlyEngine


class CipherTests(unittest.TestCase):
    def test_rfc8439_test_vector(self):
        key = bytes(range(0x80, 0xA0))
        nonce = bytes.fromhex("070000004041424344454647")
        aad = bytes.fromhex("50515253c0c1c2c3c4c5c6c7")
        plaintext = (b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip "
                     b"for the future, sunscreen would be it.")
        blob = encryption.encrypt(plaintext, key, nonce=nonce, aad=aad)
        expected_ct = bytes.fromhex(
            "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d6"
            "3dbea45e8ca9671282fafb69da92728b1a71de0a9e060b2905d6a5b67ecd3b36"
            "92ddbd7f2d778b8c9803aee328091b58fab324e4fad675945585808b4831d7bc"
            "3ff4def08e4b7a9de576d26586cec64b6116")
        expected_tag = bytes.fromhex("1ae10b594f09e26a7e902ecbd0600691")
        self.assertEqual(blob, nonce + expected_ct + expected_tag)
        self.assertEqual(encryption.decrypt(blob, key, aad=aad), plaintext)

    def test_tamper_and_wrong_key_are_refused(self):
        key = os.urandom(32)
        blob = encryption.encrypt(b"synthetic ledger", key)
        with self.assertRaises(encryption.EncryptionError):
            encryption.decrypt(blob[:-1] + bytes([blob[-1] ^ 1]), key)
        with self.assertRaises(encryption.EncryptionError):
            encryption.decrypt(blob, os.urandom(32))

    def test_password_is_salted_and_verified(self):
        key1, header1 = encryption.new_key("synthetic-password")
        key2, header2 = encryption.new_key("synthetic-password")
        self.assertNotEqual(key1, key2)
        self.assertNotEqual(header1["salt"], header2["salt"])
        self.assertEqual(encryption.key_from_header("synthetic-password", header1), key1)
        self.assertNotEqual(encryption.key_from_header("wrong-password", header1), key1)
        with self.assertRaises(encryption.EncryptionError):
            encryption.new_key("short")


class EncryptedCompanyTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-enc-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Encrypted.aera"
        self.service = CompanyService(WorkflowOnlyEngine())
        self.store = self.service.create(self.path, name="Synthetic encrypted", password="synthetic-password")
        encryption.forget_key(self.path)
        self.addCleanup(lambda: encryption.forget_key(self.path))

    def test_plaintext_does_not_appear_on_disk(self):
        raw = self.path.read_bytes()
        self.assertNotIn(b"TEST-ONLY-NOT-GNUCASH", raw)
        connection = sqlite3.connect(self.path)
        try:
            metadata = connection.execute("SELECT metadata FROM company_state").fetchone()[0]
        finally:
            connection.close()
        self.assertIn("chacha20-poly1305", metadata)
        self.assertNotIn("plaintext", metadata)

    def test_unlock_then_read_and_write(self):
        locked = CompanyStore(self.path)
        with self.assertRaises(CompanyLocked):
            locked.read()
        encryption.unlock_company(self.path, "synthetic-password")
        snapshot = CompanyStore(self.path).read()
        self.assertEqual(snapshot.metadata["name"], "Synthetic encrypted")
        self.assertEqual(snapshot.native_payload, b"TEST-ONLY-NOT-GNUCASH")
        CompanyStore(self.path).save_records(
            '{"schema_version":1,"collections":{"synthetic":"ok"}}')
        self.assertIn('"collections"', CompanyStore(self.path).load_records())

    def test_wrong_password_refused(self):
        with self.assertRaises(encryption.EncryptionError):
            encryption.unlock_company(self.path, "wrong-password")
        self.assertIsNone(encryption.key_for(self.path))

    def test_new_company_without_password_is_plaintext(self):
        other = Path(self.folder.name) / "Plain.aera"
        self.service.create(other, name="Synthetic plain")
        self.assertEqual(CompanyStore(other).read().native_payload, b"TEST-ONLY-NOT-GNUCASH")


class SecurityTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="aera-sec-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Users.aera"
        self.store = CompanyService(WorkflowOnlyEngine()).create(self.path, name="Synthetic users")

    def test_create_authenticate_and_roles(self):
        security.create_user(self.store, "Alice", "synthetic-pass1", role="admin")
        security.create_user(self.store, "Bob", "synthetic-pass2", role="user")
        self.assertEqual(security.authenticate(self.store, "alice", "synthetic-pass1")["role"], "admin")
        with self.assertRaises(security.SecurityError):
            security.authenticate(self.store, "alice", "wrong-pass")
        self.assertTrue(security.require_permission("admin", "users"))
        with self.assertRaises(security.AccessDenied):
            security.require_permission("user", "edit")
        with self.assertRaises(security.AccessDenied):
            security.require_permission("manager", "users")
        users = security.list_users(self.store)
        self.assertEqual([u["username"] for u in users], ["alice", "bob"])
        self.assertTrue(all("password_hash" not in u for u in users))

    def test_duplicate_and_weak_passwords_refused(self):
        security.create_user(self.store, "alice", "synthetic-pass1", role="admin")
        with self.assertRaises(security.SecurityError):
            security.create_user(self.store, "alice", "synthetic-pass2")
        with self.assertRaises(security.SecurityError):
            security.create_user(self.store, "carol", "short")
        with self.assertRaises(security.SecurityError):
            security.create_user(self.store, "carol", "synthetic-pass3", role="owner")

    def test_last_active_admin_is_protected(self):
        security.create_user(self.store, "alice", "synthetic-pass1", role="admin")
        with self.assertRaises(security.SecurityError):
            security.set_role(self.store, "alice", "user")
        with self.assertRaises(security.SecurityError):
            security.set_active(self.store, "alice", False)
        security.create_user(self.store, "dave", "synthetic-pass4", role="admin")
        security.set_active(self.store, "alice", False)
        with self.assertRaises(security.SecurityError):
            security.authenticate(self.store, "alice", "synthetic-pass1")


if __name__ == "__main__":
    unittest.main()
