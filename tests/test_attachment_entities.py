"""Attachments for transactions, invoices, bills, payroll runs and checks, with role-gated removal."""
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from aera import attachment_store, check_store, party_book
from aera.attachments import AttachmentAccessError, AttachmentError
from aera.backup import backup_company, restore_backup
from aera.check_flow import CheckDraft
from aera.checks import CheckLayout, LayoutField
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import PayRun
from aera.postings import record_posting
from aera.storage import CompanyStore


def layout():
    return CheckLayout(Decimal("215.90"), Decimal("88.90"), (
        LayoutField("date", Decimal("170"), Decimal("5"), Decimal("35"), Decimal("6")),
        LayoutField("payee", Decimal("20"), Decimal("25"), Decimal("120"), Decimal("8")),
        LayoutField("amount", Decimal("170"), Decimal("25"), Decimal("35"), Decimal("8")),
        LayoutField("memo", Decimal("20"), Decimal("70"), Decimal("80"), Decimal("6")),
    ))


class AttachmentEntityTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.store = CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"native bytes")
        command = SimpleNamespace(command_id="tx-1", posted_on="2026-02-01", description="Synthetic",
                                  splits=[SimpleNamespace(account_id="a" * 32, value="10.00"),
                                          SimpleNamespace(account_id="b" * 32, value="-10.00")])
        record_posting(self.store, command)
        customer = party_book.save_party(CompanyStore(self.path), {"name": "Synthetic Customer",
                                                                   "kind": "customer"})
        vendor = party_book.save_party(CompanyStore(self.path), {"name": "Synthetic Vendor",
                                                                 "kind": "vendor"})
        self.invoice_id = party_book.create_document(CompanyStore(self.path), "AR", customer["id"],
                                                     "100.00", "2026-03-01")
        self.bill_id = party_book.create_document(CompanyStore(self.path), "AP", vendor["id"],
                                                  "60.00", "2026-03-02")
        save_pay_run(CompanyStore(self.path), PayRun("RUN-1", date(2026, 3, 1), 2026, "preparer",
                                                     "draft", "", ()))
        check_store.create_book(CompanyStore(self.path), "operating", "Checking", 1001, layout())
        check_store.print_check(CompanyStore(self.path), "operating",
                                CheckDraft("DR-1", "Synthetic Vendor", Decimal("25.00"), "2026-03-03",
                                           "Invoice", (("6000", "supplies", Decimal("25.00")),)))
        self.store = CompanyStore(self.path)

    def test_every_supported_entity_kind_can_hold_attachments(self):
        cases = [
            ("transaction", "tx-1", "a1", b"transaction receipt"),
            ("invoice", self.invoice_id, "a2", b"invoice copy"),
            ("bill", self.bill_id, "a3", b"bill copy"),
            ("payroll", "RUN-1", "a4", b"payroll sheet"),
            ("check", "operating:1001", "a5", b"check image"),
        ]
        for kind, entity_id, aid, data in cases:
            with self.subTest(kind=kind):
                meta = attachment_store.add_attachment_for(self.store, kind, entity_id, aid,
                                                           f"{kind}.bin", data)
                self.assertEqual((meta["attachment_id"], meta["size"]), (aid, len(data)))
                self.assertEqual(attachment_store.get_attachment_for(
                    CompanyStore(self.path), kind, entity_id, aid), data)
                listed = attachment_store.attachments_for_entity(CompanyStore(self.path), kind, entity_id)
                self.assertEqual([item["attachment_id"] for item in listed], [aid])
        all_listed = attachment_store.list_attachments(self.store)
        self.assertEqual(set(all_listed), {"tx-1", f"invoice:{self.invoice_id}", f"bill:{self.bill_id}",
                                           "payroll:RUN-1", "check:operating:1001"})

    def test_wrong_kind_or_missing_record_is_refused(self):
        cases = [
            ("invoice", self.bill_id, "a1", b"x"),  # bill id under invoice kind
            ("bill", self.invoice_id, "a2", b"y"),
            ("payroll", "MISSING", "a3", b"z"),
            ("check", "operating:9999", "a4", b"q"),
            ("check", "missing:1001", "a5", b"r"),
            ("transaction", "tx-missing", "a6", b"s"),
            ("unknown", "tx-1", "a7", b"t"),
        ]
        before = self.store.load_records()
        for kind, entity_id, aid, data in cases:
            with self.subTest(kind=kind, entity_id=entity_id), self.assertRaises(AttachmentError):
                attachment_store.add_attachment_for(self.store, kind, entity_id, aid, "x.bin", data)
        self.assertEqual(self.store.load_records(), before)

    def test_existing_transaction_api_still_works(self):
        attachment_store.add_attachment(self.store, "tx-1", "a1", "receipt.txt", b"receipt")
        self.assertEqual(attachment_store.get_attachment(self.store, "tx-1", "a1"), b"receipt")
        self.assertEqual(attachment_store.attachments_for(self.store, "tx-1")[0]["file_name"], "receipt.txt")
        self.assertEqual(attachment_store.remove_attachment(self.store, "tx-1", "a1")["attachment_id"], "a1")

    def test_role_gated_remove_refuses_clerk_and_changes_nothing(self):
        attachment_store.add_attachment_for(self.store, "invoice", self.invoice_id, "a1",
                                            "invoice.pdf", b"invoice bytes")
        before = self.store.load_records()
        with self.assertRaises(AttachmentAccessError):
            attachment_store.remove_attachment_for(self.store, "invoice", self.invoice_id, "a1", "clerk")
        self.assertEqual(self.store.load_records(), before)
        self.assertEqual(attachment_store.get_attachment_for(self.store, "invoice", self.invoice_id, "a1"),
                         b"invoice bytes")
        removed = attachment_store.remove_attachment_for(self.store, "invoice", self.invoice_id, "a1",
                                                         "accountant")
        self.assertEqual(removed["attachment_id"], "a1")
        self.assertEqual(attachment_store.attachments_for_entity(self.store, "invoice", self.invoice_id), ())
        with self.assertRaises(AttachmentAccessError):
            attachment_store.remove_attachment(self.store, "tx-1", "missing", role="clerk")

    def test_tampered_prefixed_attachment_is_refused_on_read(self):
        import json
        attachment_store.add_attachment_for(self.store, "check", "operating:1001", "a1", "check.png",
                                            b"original image")
        raw = json.loads(self.store.load_records())
        raw["attachments"]["check:operating:1001"][0]["data"] = "bW9kaWZpZWQ="
        self.store.save_records(json.dumps(raw, sort_keys=True, separators=(",", ":")))
        with self.assertRaises(AttachmentError):
            attachment_store.get_attachment_for(self.store, "check", "operating:1001", "a1")
        with self.assertRaises(AttachmentError):
            attachment_store.list_attachments(self.store)

    def test_backup_and_restore_preserves_attachments(self):
        attachment_store.add_attachment_for(self.store, "bill", self.bill_id, "a1", "bill.pdf", b"bill bytes")
        attachment_store.add_attachment_for(self.store, "check", "operating:1001", "a2", "check.png",
                                            b"check bytes")
        backup = backup_company(self.path, Path(self.folder.name) / "backups")
        target = Path(self.folder.name) / "restored" / "Restored.aera"
        target.parent.mkdir()
        restore_backup(Path(backup["folder"]), target)
        restored = CompanyStore(target)
        self.assertEqual(attachment_store.get_attachment_for(restored, "bill", self.bill_id, "a1"),
                         b"bill bytes")
        self.assertEqual(attachment_store.get_attachment_for(restored, "check", "operating:1001", "a2"),
                         b"check bytes")


if __name__ == "__main__":
    unittest.main()
