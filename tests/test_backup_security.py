import unittest

from aera.backup_security import BackupError, decrypt_backup, encrypt_backup


class BackupSecurityTests(unittest.TestCase):
    def test_backup_round_trip_encrypts_payload_and_binds_company(self):
        payload = b"synthetic native bytes"
        encrypted = encrypt_backup(payload, "correct horse", b"company-1")
        self.assertNotEqual(encrypted, payload)
        self.assertEqual(decrypt_backup(encrypted, "correct horse", b"company-1"), payload)

    def test_wrong_password_or_company_context_fails_closed(self):
        encrypted = encrypt_backup(b"secret", "password", b"company-1")
        for password, context in (("wrong", b"company-1"), ("password", b"company-2")):
            with self.subTest(password=password, context=context), self.assertRaises(BackupError):
                decrypt_backup(encrypted, password, context)

    def test_tampered_backup_is_rejected(self):
        encrypted = bytearray(encrypt_backup(b"secret", "password", b"company-1"))
        encrypted[-1] ^= 1
        with self.assertRaises(BackupError):
            decrypt_backup(bytes(encrypted), "password", b"company-1")


if __name__ == "__main__":
    unittest.main()
