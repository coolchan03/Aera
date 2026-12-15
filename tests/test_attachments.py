import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from aera.attachments import AttachmentBook, AttachmentError, EncryptedAttachmentStore
from aera.permissions import Role, UserPermissions, PermissionDenied
from aera.storage import CompanyStore


class AttachmentTests(unittest.TestCase):
    def test_attachment_retains_hash_and_source_metadata(self):
        book = AttachmentBook()
        item = book.add("receipt", "receipt.pdf", b"synthetic receipt", "txn-1")
        self.assertEqual(len(item.content_hash), 64)
        self.assertEqual(item.transaction_id, "txn-1")

    def test_duplicate_content_is_rejected(self):
        book = AttachmentBook()
        book.add("receipt", "one.pdf", b"same", "txn-1")
        with self.assertRaises(AttachmentError):
            book.add("bill", "two.pdf", b"same", "txn-2")

    def test_identical_content_is_independent_between_companies(self):
        book = AttachmentBook()
        first = book.add("receipt", "one.pdf", b"same", "txn-1", company_id="company-1")
        second = book.add("receipt", "two.pdf", b"same", "txn-2", company_id="company-2")
        self.assertNotEqual(first.attachment_id, second.attachment_id)
        with self.assertRaises(AttachmentError):
            book.add("receipt", "duplicate.pdf", b"same", "txn-3", company_id="company-1")

    def test_transaction_listing_is_scoped_and_read_authorized(self):
        book = AttachmentBook()
        first = book.add("receipt", "one.pdf", b"one", "txn-1")
        book.add("bill", "two.pdf", b"two", "txn-2")
        self.assertEqual(book.for_transaction(" txn-1 "), (first,))
        self.assertEqual(book.for_transaction("missing"), ())
        viewer = UserPermissions("viewer-1", Role.VIEWER)
        self.assertEqual(book.for_transaction("txn-1", permissions=viewer), (first,))

    def test_transaction_listing_rejects_unauthorized_reader(self):
        book = AttachmentBook()
        book.add("receipt", "one.pdf", b"one", "txn-1")
        class DeniedPermissions:
            @staticmethod
            def authorize(action):
                raise PermissionDenied("denied")
        with self.assertRaises(PermissionDenied):
            book.for_transaction("txn-1", permissions=DeniedPermissions())

    def test_authorized_listing_is_deterministic(self):
        book = AttachmentBook()
        first = book.add("receipt", "one.pdf", b"one", "txn-1")
        second = book.add("bill", "two.pdf", b"two", "txn-2")
        viewer = UserPermissions("viewer-1", Role.VIEWER)
        self.assertEqual(book.list(permissions=viewer), tuple(sorted((first, second),
                                                                       key=lambda item: item.attachment_id)))

    def test_authorized_export_retains_metadata_hash_and_bytes(self):
        book = AttachmentBook()
        item = book.add("receipt", "one.pdf", b"one", "txn-1", company_id="company-1")
        permissions = UserPermissions("reviewer", Role.ACCOUNTANT, ("company-1",))
        exported = book.export(permissions=permissions, company_id="company-1")
        self.assertEqual(exported[0]["attachment_id"], item.attachment_id)
        self.assertEqual(exported[0]["content_hash"], item.content_hash)
        self.assertEqual(exported[0]["content"], b"one")
        self.assertIsInstance(exported[0], MappingProxyType)
        with self.assertRaises(TypeError):
            exported[0]["name"] = "changed"

    def test_export_restore_preserves_attachment_ids_hashes_and_transaction_links(self):
        with TemporaryDirectory() as directory:
            permissions = UserPermissions("accountant", Role.ACCOUNTANT, ("company-1",))
            source_path = Path(directory) / "source.aera"
            source = AttachmentBook(store=EncryptedAttachmentStore(
                source_path, "synthetic secure password", "company-1"))
            first = source.add("receipt", "receipt.pdf", b"receipt bytes", "native-txn-1",
                               company_id="company-1")
            second = source.add("check", "check.png", b"check image", "native-txn-2",
                                company_id="company-1")
            exported = source.export(permissions=permissions, company_id="company-1")
            restored_path = Path(directory) / "restored.aera"
            restored = AttachmentBook.restore_export(
                exported, EncryptedAttachmentStore(restored_path, "synthetic secure password", "company-1"),
                permissions=permissions, company_id="company-1")
            reopened = AttachmentBook(store=EncryptedAttachmentStore(
                restored_path, "synthetic secure password", "company-1"))
            expected = tuple(sorted((first, second), key=lambda item: item.attachment_id))
            self.assertEqual(restored.attachments, expected)
            self.assertEqual(reopened.attachments, expected)
            self.assertEqual(reopened.for_transaction("native-txn-1"), (first,))
            self.assertEqual(reopened.content(first.attachment_id, company_id="company-1"),
                             b"receipt bytes")
            self.assertEqual(reopened.export(company_id="company-1"), exported)

    def test_attachment_restore_rejects_tampering_wrong_scope_and_existing_store(self):
        with TemporaryDirectory() as directory:
            source = AttachmentBook()
            source.add("receipt", "receipt.pdf", b"receipt bytes", "txn-1",
                       company_id="company-1")
            exported = source.export(company_id="company-1")
            tampered = [dict(exported[0], content=b"changed")]
            target_path = Path(directory) / "target.aera"
            with self.assertRaisesRegex(AttachmentError, "hash does not match"):
                AttachmentBook.restore_export(
                    tampered, EncryptedAttachmentStore(target_path, "synthetic secure password", "company-1"))
            self.assertFalse(target_path.exists())
            with self.assertRaisesRegex(AttachmentError, "scope or fields"):
                AttachmentBook.restore_export(
                    exported, EncryptedAttachmentStore(target_path, "synthetic secure password", "company-2"))
            self.assertFalse(target_path.exists())
            existing = AttachmentBook(store=EncryptedAttachmentStore(
                target_path, "synthetic secure password", "company-1"))
            existing.add("receipt", "existing.pdf", b"existing", "txn-2", company_id="company-1")
            original_bytes = target_path.read_bytes()
            with self.assertRaisesRegex(AttachmentError, "refuses to overwrite"):
                AttachmentBook.restore_export(
                    exported, EncryptedAttachmentStore(target_path, "synthetic secure password", "company-1"))
            self.assertEqual(target_path.read_bytes(), original_bytes)

    def test_company_backup_and_attachment_export_restore_keep_source_link(self):
        with TemporaryDirectory() as directory:
            company_id = "12345678-1234-4234-8234-123456789abc"
            transaction_id = "native-transaction-001"
            native_payload = f"synthetic-native-ledger:{transaction_id}".encode("ascii")
            company_source = Path(directory) / "company-source.aera"
            company_restored = Path(directory) / "company-restored.aera"
            CompanyStore.create(company_source, {"company_id": company_id}, native_payload)
            backup = CompanyStore(company_source).create_backup("synthetic secure password")
            CompanyStore.restore_backup(company_restored, backup, "synthetic secure password",
                                        company_id=company_id)

            attachment_source = Path(directory) / "attachments-source.aera"
            attachments = AttachmentBook(store=EncryptedAttachmentStore(
                attachment_source, "synthetic secure password", company_id))
            item = attachments.add("receipt", "source.pdf", b"verified source evidence",
                                   transaction_id, company_id=company_id)
            exported = attachments.export(company_id=company_id)
            attachment_restored = Path(directory) / "attachments-restored.aera"
            restored = AttachmentBook.restore_export(
                exported, EncryptedAttachmentStore(
                    attachment_restored, "synthetic secure password", company_id),
                company_id=company_id)

            restored_company = CompanyStore(company_restored).read()
            reopened_attachments = AttachmentBook(store=EncryptedAttachmentStore(
                attachment_restored, "synthetic secure password", company_id))
            self.assertEqual(restored_company.native_payload, native_payload)
            self.assertEqual(restored.attachments[0], item)
            self.assertEqual(reopened_attachments.attachments[0].transaction_id, transaction_id)
            self.assertIn(transaction_id.encode("ascii"), restored_company.native_payload)
            self.assertEqual(reopened_attachments.content(item.attachment_id,
                                                          company_id=company_id),
                             b"verified source evidence")

    def test_export_fails_closed_on_content_hash_mismatch(self):
        book = AttachmentBook()
        item = book.add("receipt", "one.pdf", b"one", "txn-1")
        book._content[item.attachment_id] = b"tampered"
        with self.assertRaises(AttachmentError):
            book.export()

    def test_attachment_mutation_requires_review_or_accounting_role(self):
        viewer = UserPermissions("viewer-1", Role.VIEWER)
        with self.assertRaises(PermissionDenied):
            AttachmentBook().add("receipt", "receipt.pdf", b"data", "txn-1", permissions=viewer)

    def test_permission_user_id_is_normalized(self):
        permissions = UserPermissions(" reviewer-1 ", Role.ACCOUNTANT)
        self.assertEqual(permissions.user_id, "reviewer-1")

    def test_attachment_access_honors_company_scope(self):
        permissions = UserPermissions("reviewer", Role.ACCOUNTANT, ("company-1",))
        book = AttachmentBook()
        book.add("receipt", "receipt.pdf", b"data", "txn-1",
                 permissions=permissions, company_id="company-1")
        with self.assertRaises(PermissionDenied):
            book.list(permissions=permissions, company_id="company-2")

    def test_attachment_content_can_be_retrieved_with_read_authorization(self):
        book = AttachmentBook()
        item = book.add("receipt", "receipt.pdf", b"receipt-bytes", "txn-1")
        self.assertEqual(book.content(item.attachment_id), b"receipt-bytes")
        viewer = UserPermissions("viewer-1", Role.VIEWER)
        self.assertEqual(book.content(item.attachment_id, permissions=viewer), b"receipt-bytes")
        with self.assertRaises(AttachmentError):
            book.content("missing")

    def test_attachment_reads_filter_by_bound_company(self):
        book = AttachmentBook()
        item = book.add("receipt", "receipt.pdf", b"company-one", "txn-1",
                        company_id="company-1")
        book.add("receipt", "other.pdf", b"company-two", "txn-1",
                 company_id="company-2")
        self.assertEqual(book.list(company_id="company-1"), (item,))
        self.assertEqual(book.for_transaction("txn-1", company_id="company-1"), (item,))
        with self.assertRaises(AttachmentError):
            book.content(item.attachment_id, company_id="company-2")

    def test_unscoped_reader_cannot_read_bound_company_attachments(self):
        book = AttachmentBook()
        item = book.add("receipt", "receipt.pdf", b"bound", "txn-1", company_id="company-1")
        viewer = UserPermissions("viewer", Role.VIEWER)
        with self.assertRaises(PermissionDenied):
            book.content(item.attachment_id, permissions=viewer)
        with self.assertRaises(PermissionDenied):
            book.list(permissions=viewer)

    def test_attachment_company_scope_is_canonicalized_before_filtering(self):
        book = AttachmentBook()
        item = book.add("receipt", "receipt.pdf", b"company-one", "txn-1",
                        company_id="company-1")
        self.assertEqual(book.list(company_id=" company-1 "), (item,))
        self.assertEqual(book.for_transaction("txn-1", company_id=" company-1 "), (item,))
        self.assertEqual(book.content(item.attachment_id, company_id=" company-1 "), b"company-one")

    def test_attachment_rejects_blank_company_binding(self):
        with self.assertRaises(AttachmentError):
            AttachmentBook().add("receipt", "receipt.pdf", b"data", "txn-1",
                                 company_id=" ")
        with self.assertRaises(AttachmentError):
            AttachmentBook().list(company_id=" ")

    def test_attachment_batch_is_atomic(self):
        book = AttachmentBook()
        with self.assertRaises(AttachmentError):
            book.add_batch((
                {"kind": "receipt", "name": "one.pdf", "content": b"one", "transaction_id": "txn-1"},
                {"kind": "receipt", "name": "duplicate.pdf", "content": b"one", "transaction_id": "txn-2"},
            ))
        self.assertEqual(book.attachments, ())

    def test_attachment_batch_returns_recorded_items(self):
        book = AttachmentBook()
        items = book.add_batch((
            {"kind": "receipt", "name": "one.pdf", "content": b"one", "transaction_id": "txn-1"},))
        self.assertEqual(items[0].transaction_id, "txn-1")

    def test_encrypted_attachment_store_round_trips_without_plaintext_metadata_or_content(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "company-attachments.aera"
            store = EncryptedAttachmentStore(path, "synthetic secure password", "company-1")
            book = AttachmentBook(store=store)
            content = b"unique private receipt payload"
            item = book.add("receipt", "private-invoice-name.pdf", content, "txn-1",
                            company_id="company-1")

            persisted = path.read_bytes()
            self.assertNotIn(content, persisted)
            self.assertNotIn(b"private-invoice-name.pdf", persisted)
            self.assertNotIn(item.content_hash.encode("ascii"), persisted)
            reopened = AttachmentBook(store=EncryptedAttachmentStore(
                path, "synthetic secure password", "company-1"))
            self.assertEqual(reopened.attachments, (item,))
            self.assertEqual(reopened.content(item.attachment_id, company_id="company-1"), content)

    def test_encrypted_attachment_store_rejects_wrong_password_context_and_tampering(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "company-attachments.aera"
            store = EncryptedAttachmentStore(path, "synthetic secure password", "company-1")
            book = AttachmentBook(store=store)
            book.add("receipt", "private.pdf", b"secret", "txn-1", company_id="company-1")
            for password, company_id in (("wrong secure password", "company-1"),
                                         ("synthetic secure password", "company-2")):
                with self.subTest(company=company_id), self.assertRaises(AttachmentError):
                    AttachmentBook(store=EncryptedAttachmentStore(path, password, company_id))
            corrupted = bytearray(path.read_bytes())
            corrupted[-1] ^= 1
            path.write_bytes(corrupted)
            with self.assertRaises(AttachmentError):
                AttachmentBook(store=EncryptedAttachmentStore(
                    path, "synthetic secure password", "company-1"))

    def test_encrypted_attachment_store_rotation_reopens_under_new_password(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "company-attachments.aera"
            store = EncryptedAttachmentStore(path, "old secure password", "company-1")
            book = AttachmentBook(store=store)
            item = book.add("receipt", "private.pdf", b"secret", "txn-1", company_id="company-1")
            store.rotate_key("old secure password", "new secure password")
            reopened = AttachmentBook(store=EncryptedAttachmentStore(
                path, "new secure password", "company-1"))
            self.assertEqual(reopened.content(item.attachment_id, company_id="company-1"), b"secret")
            with self.assertRaises(AttachmentError):
                AttachmentBook(store=EncryptedAttachmentStore(
                    path, "old secure password", "company-1"))


if __name__ == "__main__":
    unittest.main()
