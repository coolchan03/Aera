import unittest
import os

from aera.backup_security import (BackupError, BackupRotator, backup_context, decrypt_backup,
                                  encrypt_backup, rotate_backup_key)
from aera.storage import CompanyStore
from aera.permissions import PermissionDenied, Role, UserPermissions
from pathlib import Path
import tempfile
import stat
from unittest.mock import patch


class BackupSecurityTests(unittest.TestCase):
    def test_cli_creates_and_restores_encrypted_backup_files(self):
        from aera.cli import main
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            backup = Path(folder) / "source.aerabackup"
            restored = Path(folder) / "restored.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            self.assertEqual(main(["backup-create", str(source), str(backup), "password"]), 0)
            self.assertTrue(backup.is_file())
            self.assertEqual(main(["backup-restore", str(restored), str(backup), "password"]), 0)
            self.assertEqual(CompanyStore(restored).read().native_payload, b"native")

    def test_cli_rotates_encrypted_backup_key(self):
        from aera.cli import main
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            backup = Path(folder) / "source.aerabackup"
            rotated = Path(folder) / "rotated.aerabackup"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            main(["backup-create", str(source), str(backup), "old-password"])
            self.assertEqual(main(["backup-rotate", str(backup), str(rotated), "old-password", "new-password"]), 0)
            self.assertEqual(decrypt_backup(rotated.read_bytes(), "new-password",
                                            backup_context(rotated.read_bytes())),
                             source.read_bytes())

    def test_cli_saves_rotating_company_backup_with_retention(self):
        from aera.cli import main
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            backups = Path(folder) / "backups"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            self.assertEqual(main(["backup-save-rotating", str(source), str(backups), "password", "1"]), 0)
            retained = sorted(backups.glob("aera-*.backup"))
            self.assertEqual(len(retained), 1)
            self.assertEqual(decrypt_backup(retained[0].read_bytes(), "password",
                                            backup_context(retained[0].read_bytes())), source.read_bytes())

    def test_cli_verifies_all_retained_company_backups(self):
        from aera.cli import main
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            backups = Path(folder) / "backups"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            main(["backup-save-rotating", str(source), str(backups), "password", "2"])
            result = main(["backup-verify", str(source), str(backups), "password", "2"])
            self.assertEqual(result, 0)

    def test_cli_restores_latest_verified_company_backup(self):
        from aera.cli import main
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            backups = Path(folder) / "backups"
            restored = Path(folder) / "restored.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            main(["backup-save-rotating", str(source), str(backups), "password", "2"])
            self.assertEqual(main(["backup-restore-latest", str(restored), str(backups),
                                   "password", "2"]), 0)
            self.assertEqual(CompanyStore(restored).read().native_payload, b"native")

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

    def test_backup_key_rotation_requires_old_key_and_preserves_context(self):
        encrypted = encrypt_backup(b"secret", "old-password", b"company-1")
        rotated = rotate_backup_key(encrypted, "old-password", "new-password", b"company-1")
        self.assertEqual(decrypt_backup(rotated, "new-password", b"company-1"), b"secret")
        with self.assertRaises(BackupError):
            rotate_backup_key(encrypted, "wrong-password", "new-password", b"company-1")
        with self.assertRaises(BackupError):
            decrypt_backup(rotated, "new-password", b"company-2")

    def test_company_store_backup_rotation_honors_admin_permission(self):
        encrypted = encrypt_backup(b"secret", "old-password", b"company-1")
        viewer = UserPermissions("viewer", Role.VIEWER, ("company-1",))
        admin = UserPermissions("admin", Role.ADMIN)
        with self.assertRaises(PermissionDenied):
            CompanyStore.rotate_backup(encrypted, "old-password", "new-password",
                                       b"company-1", permissions=viewer,
                                       company_id="company-1")
        rotated = CompanyStore.rotate_backup(encrypted, "old-password", "new-password",
                                             b"company-1", permissions=admin,
                                             company_id="company-1")
        self.assertEqual(decrypt_backup(rotated, "new-password", b"company-1"), b"secret")

    def test_failed_backup_encryption_does_not_publish_audit_event(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            store = CompanyStore(source)
            with patch("aera.storage.encrypt_backup", side_effect=RuntimeError("synthetic crypto failure")):
                with self.assertRaises(RuntimeError):
                    store.create_backup("password")
            self.assertNotIn("backup.created", [event["action"] for event in store.audit_events()])

    def test_successful_backup_contains_its_committed_audit_event(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            store = CompanyStore(source)
            envelope = store.create_backup("password")
            restored_bytes = decrypt_backup(envelope, "password", backup_context(envelope))
            restored = Path(folder) / "restored.aera"
            restored.write_bytes(restored_bytes)
            self.assertEqual(CompanyStore(restored).audit_events()[-1]["action"], "backup.created")

    def test_oversized_backup_context_fails_with_domain_error(self):
        with self.assertRaises(BackupError):
            encrypt_backup(b"secret", "password", b"x" * 256)

    def test_low_level_backup_enforces_strong_passwords(self):
        for password in ("short", "        "):
            with self.subTest(password=repr(password)), self.assertRaises(BackupError):
                encrypt_backup(b"secret", password, b"company")
        encrypted = encrypt_backup(b"secret", "password", b"company")
        for password in ("short", "        "):
            with self.subTest(password=repr(password)), self.assertRaises(BackupError):
                decrypt_backup(encrypted, password, b"company")

    def test_company_store_backup_and_restore_are_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            restored = Path(folder) / "restored.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            envelope = CompanyStore(source).create_backup("password")
            CompanyStore.restore_backup(restored, envelope, "password")
            self.assertEqual(CompanyStore(restored).read().native_payload, b"native")
            with self.assertRaises(FileExistsError):
                CompanyStore.restore_backup(restored, envelope, "password")

    def test_backup_and_restore_are_retained_in_audit_history(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            restored = Path(folder) / "restored.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            envelope = CompanyStore(source).create_backup("password")
            CompanyStore.restore_backup(restored, envelope, "password")
            self.assertEqual(CompanyStore(source).audit_events()[-1]["action"], "backup.created")
            self.assertEqual(CompanyStore(restored).audit_events()[-1]["action"], "backup.restored")

    def test_company_store_default_backup_context_is_company_bound(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            restored = Path(folder) / "restored.aera"
            company_id = "12345678-1234-4234-8234-123456789abc"
            CompanyStore.create(source, {"company_id": company_id}, b"native")
            envelope = CompanyStore(source).create_backup("password")
            self.assertEqual(backup_context(envelope), company_id.encode("ascii"))
            with self.assertRaises(BackupError):
                decrypt_backup(envelope, "password", b"")
            CompanyStore.restore_backup(restored, envelope, "password")

    def test_company_store_rejects_weak_backup_passwords(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            for password in ("short", "        "):
                with self.subTest(password=repr(password)), self.assertRaises(ValueError):
                    CompanyStore(source).create_backup(password)

    def test_company_store_backup_and_restore_honor_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            restored = Path(folder) / "restored.aera"
            company_id = "12345678-1234-4234-8234-123456789abc"
            CompanyStore.create(source, {"company_id": company_id}, b"native")
            store = CompanyStore(source)
            viewer = UserPermissions("viewer", Role.VIEWER, (company_id,))
            admin = UserPermissions("admin", Role.ADMIN)
            with self.assertRaises(PermissionDenied):
                store.create_backup("password", permissions=viewer)
            compact_upper = company_id.replace("-", "").upper()
            envelope = store.create_backup("password", permissions=admin,
                                           company_id=compact_upper)
            with self.assertRaises(PermissionDenied):
                CompanyStore.restore_backup(restored, envelope, "password",
                                            permissions=viewer, company_id=company_id)
            CompanyStore.restore_backup(restored, envelope, "password",
                                        permissions=admin, company_id=compact_upper)

    def test_restore_rejects_payload_for_a_different_company_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            wrong_target = Path(folder) / "wrong.aera"
            company_id = "12345678-1234-4234-8234-123456789abc"
            CompanyStore.create(source, {"company_id": company_id}, b"native")
            envelope = CompanyStore(source).create_backup("password")
            with self.assertRaises(ValueError):
                CompanyStore.restore_backup(wrong_target, envelope, "password",
                                            company_id="98765432-4321-4234-8234-123456789abc")
            self.assertFalse(wrong_target.exists())

    def test_create_rejects_a_custom_context_for_a_scoped_company(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            company_id = "12345678-1234-4234-8234-123456789abc"
            CompanyStore.create(source, {"company_id": company_id}, b"native")
            with self.assertRaises(ValueError):
                CompanyStore(source).create_backup(
                    "password", b"unrelated-context", company_id=company_id)

    def test_create_rejects_a_different_company_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            CompanyStore.create(source, {"company_id": "12345678-1234-4234-8234-123456789abc"}, b"native")
            with self.assertRaises(ValueError):
                CompanyStore(source).create_backup(
                    "password", company_id="98765432-4321-4234-8234-123456789abc")

    def test_rotation_rejects_a_different_company_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.aera"
            company_id = "12345678-1234-4234-8234-123456789abc"
            CompanyStore.create(source, {"company_id": company_id}, b"native")
            envelope = CompanyStore(source).create_backup("password")
            with self.assertRaises(ValueError):
                CompanyStore.rotate_backup(
                    envelope, "password", "new-password",
                    company_id="98765432-4321-4234-8234-123456789abc")

    def test_rotator_keeps_bounded_newest_backups(self):
        with tempfile.TemporaryDirectory() as folder:
            rotator = BackupRotator(Path(folder), keep=2)
            first = rotator.save(b"one", "password", b"company")
            second = rotator.save(b"two", "password", b"company")
            third = rotator.save(b"three", "password", b"company")
            self.assertFalse(first.exists())
            self.assertEqual(len(rotator.list()), 2)
            self.assertEqual(decrypt_backup(rotator.list()[0].read_bytes(), "password", b"company"), b"three")
            self.assertEqual(decrypt_backup(rotator.list()[1].read_bytes(), "password", b"company"), b"two")

    def test_rotator_backup_names_include_unique_collision_safe_suffixes(self):
        with tempfile.TemporaryDirectory() as folder:
            rotator = BackupRotator(Path(folder), keep=3)
            first = rotator.save(b"one", "password", b"company")
            second = rotator.save(b"two", "password", b"company")
            self.assertNotEqual(first.name, second.name)

    def test_rotator_uses_filename_timestamp_when_filesystem_times_tie(self):
        with tempfile.TemporaryDirectory() as folder:
            rotator = BackupRotator(Path(folder), keep=3)
            older = rotator.save(b"old", "password", b"company")
            newer = rotator.save(b"new", "password", b"company")
            same_time = 1_600_000_000_000_000_000
            os.utime(older, ns=(same_time, same_time))
            os.utime(newer, ns=(same_time, same_time))
            self.assertEqual(older.stat().st_mtime_ns, newer.stat().st_mtime_ns)
            self.assertEqual(rotator.list(), [newer, older])

    def test_rotator_backup_file_is_private(self):
        with tempfile.TemporaryDirectory() as folder:
            path = BackupRotator(Path(folder)).save(b"secret", "password", b"company")
            if hasattr(stat, "S_IMODE") and os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_rotator_verifies_all_retained_backups_and_fails_closed_on_tamper(self):
        with tempfile.TemporaryDirectory() as folder:
            rotator = BackupRotator(Path(folder), keep=2)
            rotator.save(b"one", "password", b"company")
            rotator.save(b"two", "password", b"company")
            self.assertEqual(len(rotator.verify("password", b"company")), 2)
            newest = rotator.list()[0]
            tampered = bytearray(newest.read_bytes())
            tampered[-1] ^= 1
            newest.write_bytes(bytes(tampered))
            with self.assertRaises(BackupError):
                rotator.verify("password", b"company")

    def test_rotator_restores_newest_verified_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            rotator = BackupRotator(Path(folder), keep=2)
            rotator.save(b"old", "password", b"company")
            rotator.save(b"new", "password", b"company")
            self.assertEqual(rotator.restore_latest("password", b"company"), b"new")
            with self.assertRaises(BackupError):
                rotator.restore_latest("wrong", b"company")


if __name__ == "__main__":
    unittest.main()
