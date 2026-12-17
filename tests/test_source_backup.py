"""Source attachments survive one bundled company backup and restore (M18.04).

A company posts two transactions (a $45.00 supply receipt and a $1,200.00 rent
check). Three attachments are linked: a receipt image and a check image on the
two ledger transactions, and a vendor bill PDF on AR/AP bill B-7, which is not
a ledger transaction. After backup and restore into new files, each attachment
must keep its ID, bytes, hash and link, and the restored native ledger must
still hold both transactions.
"""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import unittest

from aera.attachments import AttachmentBook, EncryptedAttachmentStore
from aera.company import CompanyService
from aera.engine import NativeResult
from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.permissions import PermissionDenied, Role, UserPermissions
from aera.source_backup import (SourceBackupError, create_source_backup, restore_source_backup,
                                source_backup_company, verify_source_links)

EXPENSE, CASH = "1" * 32, "2" * 32
PASSWORD = "correct horse battery"
STORE_PASSWORD = "attachment secret 1"


class LedgerEngine:
    """Engine double whose transaction history travels inside the native payload."""

    @staticmethod
    def book(company_id):
        return BookView(company_id, "USD", 100, (
            AccountView(EXPENSE, company_id, "USD", 100, "EXPENSE"),
            AccountView(CASH, company_id, "USD", 100, "ASSET")))

    @staticmethod
    def details(payload):
        ids = [part for part in payload.decode("ascii").split("|")[1:] if part]
        return {"transactions": [{"id": item, "splits": []} for item in ids]}

    def create(self, profile, _template):
        return NativeResult(b"company|", self.book(profile.company_id), details=self.details(b"company|"))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.book(metadata["company_id"]), details=self.details(payload))

    def post(self, payload, metadata, posting):
        transaction_id = str(uuid4())
        updated = payload + transaction_id.replace("-", "").encode("ascii") + b"|"
        return NativeResult(updated, self.book(metadata["company_id"]), transaction_id,
                            self.details(updated))


class SourceBackupTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.service = CompanyService(LedgerEngine())
        self.path = self.root / "Books.aera"
        self.company_id = self.service.create(self.path, name="Source test").read().metadata["company_id"]
        self.admin = UserPermissions("owner", Role.ADMIN, (self.company_id,))
        self.bookkeeper = UserPermissions("keeper", Role.BOOKKEEPER, (self.company_id,))
        self.transactions = [self.post("45.00", "Supplies"), self.post("1200.00", "Rent")]
        self.attachments = AttachmentBook(store=EncryptedAttachmentStore(
            self.root / "attachments.enc", STORE_PASSWORD, self.company_id))
        self.attachments.add_batch([
            {"kind": "receipt", "name": "supplies.jpg", "content": b"receipt-image",
             "transaction_id": self.transactions[0]},
            {"kind": "check", "name": "check-1001.png", "content": b"check-image",
             "transaction_id": self.transactions[1]},
            {"kind": "bill", "name": "B-7.pdf", "content": b"%PDF-bill", "transaction_id": "B-7"},
        ], permissions=self.bookkeeper, company_id=self.company_id)
        self.generation = 2

    def tearDown(self):
        self.folder.cleanup()

    def post(self, amount, memo):
        generation = getattr(self, "generation", 0)
        receipt = self.service.post(self.path, PostingCommand(
            str(uuid4()), self.company_id, "2026-12-10", "USD", memo,
            (SplitInput(EXPENSE, amount, memo), SplitInput(CASH, "-" + amount, memo))),
            expected_generation=generation, actor="owner", approved=True, permissions=None)
        self.generation = generation + 1
        return receipt.native_transaction_id

    def restore(self, envelope, *, permissions=None, others=("B-7",), suffix="restored"):
        return restore_source_backup(
            envelope, PASSWORD, self.root / f"{suffix}.aera",
            EncryptedAttachmentStore(self.root / f"{suffix}-attachments.enc", STORE_PASSWORD,
                                     self.company_id),
            service=self.service, permissions=permissions or self.admin, other_source_ids=others)

    def test_bundle_restores_company_and_attachments_with_links_intact(self):
        before = verify_source_links(self.service, self.path, self.attachments,
                                     permissions=self.bookkeeper, other_source_ids=("B-7",))
        self.assertTrue(before["tied"])
        envelope = create_source_backup(self.path, self.attachments, PASSWORD,
                                        permissions=self.bookkeeper)
        self.assertEqual(source_backup_company(envelope), self.company_id)
        result = self.restore(envelope)
        self.assertEqual((result["attachments"], result["generation"]), (3, 2))
        self.assertEqual(sorted(result["linked"].values()), ["ledger", "ledger", "other_source"])
        restored = AttachmentBook(store=EncryptedAttachmentStore(
            self.root / "restored-attachments.enc", STORE_PASSWORD, self.company_id))
        original = {item.attachment_id: item for item in self.attachments.attachments}
        for item in restored.attachments:
            self.assertEqual(item, original[item.attachment_id])
            content = restored.content(item.attachment_id, permissions=self.admin,
                                       company_id=self.company_id)
            self.assertEqual(hashlib.sha256(content).hexdigest(), item.content_hash)
        self.assertEqual([item.name for item in restored.for_transaction(self.transactions[1])],
                         ["check-1001.png"])
        after = verify_source_links(self.service, self.root / "restored.aera", restored,
                                    permissions=self.admin, other_source_ids=("B-7",))
        self.assertEqual(dict(after["linked"]), dict(before["linked"]))

    def test_broken_link_rolls_back_and_leaves_nothing(self):
        envelope = create_source_backup(self.path, self.attachments, PASSWORD,
                                        permissions=self.bookkeeper)
        with self.assertRaisesRegex(SourceBackupError, "missing from the restored ledger"):
            self.restore(envelope, others=())
        self.assertFalse((self.root / "restored.aera").exists())
        self.assertFalse((self.root / "restored-attachments.enc").exists())
        self.assertEqual(self.restore(envelope)["attachments"], 3)

    def test_access_is_enforced_for_backup_and_restore(self):
        viewer = UserPermissions("viewer", Role.VIEWER, (self.company_id,))
        with self.assertRaises(PermissionDenied):
            create_source_backup(self.path, self.attachments, PASSWORD, permissions=viewer)
        other = UserPermissions("keeper2", Role.BOOKKEEPER, ("another-company",))
        with self.assertRaises(PermissionDenied):
            create_source_backup(self.path, self.attachments, PASSWORD, permissions=other)
        envelope = create_source_backup(self.path, self.attachments, PASSWORD,
                                        permissions=self.bookkeeper)
        with self.assertRaises(PermissionDenied):
            self.restore(envelope, permissions=self.bookkeeper)
        self.assertFalse((self.root / "restored.aera").exists())

    def test_tampered_or_wrong_password_bundle_is_refused(self):
        envelope = bytearray(create_source_backup(self.path, self.attachments, PASSWORD,
                                                  permissions=self.bookkeeper))
        envelope[-5] ^= 1
        with self.assertRaisesRegex(SourceBackupError, "authentication"):
            self.restore(bytes(envelope))
        envelope[-5] ^= 1
        with self.assertRaisesRegex(SourceBackupError, "authentication"):
            restore_source_backup(bytes(envelope), "wrong password 1", self.root / "x.aera",
                                  EncryptedAttachmentStore(self.root / "x.enc", STORE_PASSWORD,
                                                           self.company_id),
                                  service=self.service, permissions=self.admin)
        self.assertFalse((self.root / "x.aera").exists())

    def test_restore_never_overwrites(self):
        envelope = create_source_backup(self.path, self.attachments, PASSWORD,
                                        permissions=self.bookkeeper)
        (self.root / "restored.aera").write_bytes(b"keep me")
        with self.assertRaisesRegex(SourceBackupError, "overwrite"):
            self.restore(envelope)
        self.assertEqual((self.root / "restored.aera").read_bytes(), b"keep me")


if __name__ == "__main__":
    unittest.main()
