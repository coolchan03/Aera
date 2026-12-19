import os
import stat
import tempfile
import unittest
from pathlib import Path

from aera import secret_store
from aera.secret_store import SecretStoreError

SECRET = "https://synthetic-user:synthetic-secret@example.test/simplefin"


def _fake_protect(data):
    return b"X" + bytes(b ^ 0x5A for b in data)


def _fake_unprotect(data):
    if not data.startswith(b"X"):
        raise SecretStoreError("bad header")
    return bytes(b ^ 0x5A for b in data[1:])


class SecretStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def test_round_trip_uses_protected_bytes_not_plain_text(self):
        path = secret_store.save_secret(self.folder.name, "simplefin", SECRET, protect=_fake_protect)
        raw = path.read_bytes()
        self.assertNotIn(b"synthetic-secret", raw)
        self.assertEqual(secret_store.load_secret(self.folder.name, "simplefin", unprotect=_fake_unprotect), SECRET)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_missing_secret_returns_none_and_clear_reports_removal(self):
        self.assertIsNone(secret_store.load_secret(self.folder.name, "simplefin", unprotect=_fake_unprotect))
        self.assertFalse(secret_store.clear_secret(self.folder.name, "simplefin"))
        secret_store.save_secret(self.folder.name, "simplefin", SECRET, protect=_fake_protect)
        self.assertTrue(secret_store.clear_secret(self.folder.name, "simplefin"))
        self.assertFalse(secret_store.clear_secret(self.folder.name, "simplefin"))
        self.assertIsNone(secret_store.load_secret(self.folder.name, "simplefin", unprotect=_fake_unprotect))

    def test_damaged_or_foreign_file_is_refused_without_leaking_contents(self):
        folder = Path(self.folder.name)
        (folder / "simplefin.secret").write_bytes(b"not a protected secret")
        with self.assertRaises(SecretStoreError) as cm:
            secret_store.load_secret(folder, "simplefin", unprotect=_fake_unprotect)
        self.assertNotIn("not a protected", str(cm.exception))
        self.assertIn("remove it", str(cm.exception).lower())

    def test_empty_secret_and_unsafe_names_are_refused(self):
        for value in ("", "   ", None):
            with self.assertRaises(SecretStoreError):
                secret_store.save_secret(self.folder.name, "simplefin", value, protect=_fake_protect)
        for name in ("../x", "Upper", "a/b", "", "x" * 40):
            with self.assertRaises(SecretStoreError):
                secret_store.save_secret(self.folder.name, name, SECRET, protect=_fake_protect)

    def test_default_storage_is_windows_only(self):
        self.assertEqual(secret_store.supported(), os.name == "nt")
        if os.name != "nt":
            with self.assertRaises(SecretStoreError) as cm:
                secret_store.save_secret(self.folder.name, "simplefin", SECRET)
            self.assertIn("AERA_SIMPLEFIN_ACCESS_URL", str(cm.exception))
            self.assertNotIn("synthetic-secret", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
