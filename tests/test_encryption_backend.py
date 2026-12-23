"""The library cipher and the built-in one read and write the same company-file bytes."""
import unittest
from unittest import mock

from aera import encryption

KEY, NONCE = bytes(range(32)), bytes(range(12))


class BackendTests(unittest.TestCase):
    def test_the_library_is_used_when_it_is_installed(self):
        self.assertIsNotNone(encryption.ChaCha20Poly1305)

    def test_both_implementations_give_identical_output(self):
        for text, aad in ((b"", b""), (b"a" * 1000, b""), (b"synthetic ledger", b"header")):
            library = encryption.encrypt(text, KEY, nonce=NONCE, aad=aad)
            with mock.patch.object(encryption, "ChaCha20Poly1305", None):
                builtin = encryption.encrypt(text, KEY, nonce=NONCE, aad=aad)
                self.assertEqual(encryption.decrypt(library, KEY, aad=aad), text)
            self.assertEqual(library, builtin)
            self.assertEqual(encryption.decrypt(builtin, KEY, aad=aad), text)

    def test_damage_is_reported_the_same_way(self):
        blob = bytearray(encryption.encrypt(b"synthetic", KEY))
        blob[-1] ^= 1
        with self.assertRaises(encryption.EncryptionError):
            encryption.decrypt(bytes(blob), KEY)
