import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from aera.attachments import AttachmentBook, AttachmentError, EncryptedAttachmentStore
from aera.permissions import Role, UserPermissions, PermissionDenied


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
