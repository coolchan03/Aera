import unittest

from aera.attachments import AttachmentBook, AttachmentError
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

    def test_attachment_mutation_requires_review_or_accounting_role(self):
        viewer = UserPermissions("viewer-1", Role.VIEWER)
        with self.assertRaises(PermissionDenied):
            AttachmentBook().add("receipt", "receipt.pdf", b"data", "txn-1", permissions=viewer)

    def test_permission_user_id_is_normalized(self):
        permissions = UserPermissions(" reviewer-1 ", Role.ACCOUNTANT)
        self.assertEqual(permissions.user_id, "reviewer-1")


if __name__ == "__main__":
    unittest.main()
