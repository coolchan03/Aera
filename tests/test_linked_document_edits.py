"""Posted transactions that belong to an invoice, bill, customer payment or bill payment (arap_links) are not
edited or deleted silently. Default: refused, naming the document. Owner override: written, and the audit entry
records which document links were broken. Synthetic data only; the ledger here is a controlled test double."""
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from aera.arap_posting import Link, _save_link
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import NativeResult
from aera.models import SplitInput
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
INVOICE_TXN = "c" * 32
OTHER_TXN = "f" * 32
REASON = "Synthetic correction of amount"


def _transaction(txn_id, posted_on, description, amount_cents):
    return {"id": txn_id, "posted_on": posted_on, "description": description, "splits": [
        {"id": uuid4().hex, "account_id": BANK, "value": {"num": amount_cents, "denom": 100}, "memo": "",
         "reconcile": "n", "reconciled_at": ""},
        {"id": uuid4().hex, "account_id": INCOME, "value": {"num": -amount_cents, "denom": 100}, "memo": "",
         "reconcile": "n", "reconciled_at": ""}]}


class FakeLedger(DemoEngine):
    """Controlled test double: transactions live in the JSON payload. It is not GnuCash."""

    def __init__(self, seed=()):
        self.seed = list(seed)

    @staticmethod
    def _load(payload):
        return json.loads(payload.decode("utf-8"))["transactions"]

    @staticmethod
    def _bytes(transactions):
        return json.dumps({"transactions": transactions}, sort_keys=True).encode("utf-8")

    def create(self, profile, template):
        return NativeResult(self._bytes(self.seed), self.view(asdict(profile)))

    def inspect(self, payload, metadata):
        return NativeResult(payload, self.view(metadata), details={"transactions": self._load(payload)})

    def edit_transaction(self, payload, metadata, transaction_id, posting, *, override_reconciled):
        rows = [t for t in self._load(payload) if t["id"] != transaction_id]
        rows.append({"id": transaction_id, "posted_on": posting.posted_on.isoformat(),
                     "description": posting.description, "splits": [
                         {"id": uuid4().hex, "account_id": s.account_id, "value": {"num": s.value_minor, "denom": 100},
                          "memo": s.memo, "reconcile": "n", "reconciled_at": ""} for s in posting.splits]})
        return NativeResult(self._bytes(rows), self.view(metadata), details={"transactions": rows})

    def delete_transaction(self, payload, metadata, transaction_id, *, override_reconciled):
        rows = [t for t in self._load(payload) if t["id"] != transaction_id]
        return NativeResult(self._bytes(rows), self.view(metadata), details={"transactions": rows})


class LinkedDocumentEditTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "linked.aera"
        seed = [_transaction(INVOICE_TXN, "2026-03-02", "Synthetic invoice INV-1", 1000),
                _transaction(OTHER_TXN, "2026-03-03", "Synthetic plain receipt", 500)]
        self.engine = FakeLedger(seed)
        self.service = CompanyService(self.engine)
        self.service.create(self.path, name="Synthetic linked documents")
        self.store = CompanyStore(self.path)
        _save_link(self.store, Link("INV-1", "AR", "INV-1", "", str(uuid4()), INVOICE_TXN, "2026-03-02"))

    def _generation(self):
        return self.store.read().generation

    def _payload(self):
        return self.store.read().native_payload

    def _audit_entries(self):
        return load_state(self.store).get("audit") or []

    def _edit(self, transaction_id=INVOICE_TXN, **extra):
        return self.service.edit_transaction(
            self.path, command_id=str(uuid4()), transaction_id=transaction_id, description="Corrected",
            posted_on="2026-03-02", splits=(SplitInput(BANK, "12.00"), SplitInput(INCOME, "-12.00")),
            reason=REASON, expected_generation=self._generation(), actor="synthetic-owner", approved=True,
            **extra)

    def _delete(self, transaction_id=INVOICE_TXN, **extra):
        return self.service.delete_transaction(
            self.path, command_id=str(uuid4()), transaction_id=transaction_id, reason=REASON,
            expected_generation=self._generation(), actor="synthetic-owner", approved=True, **extra)

    def test_edit_of_invoice_posting_is_refused_by_default_and_names_the_invoice(self):
        before, generation = self._payload(), self._generation()
        with self.assertRaises(ValueError) as ctx:
            self._edit()
        message = str(ctx.exception)
        self.assertIn("invoice INV-1", message)
        self.assertIn("Nothing was written", message)
        self.assertEqual((self._payload(), self._generation()), (before, generation))
        self.assertEqual(self._audit_entries(), [])

    def test_delete_of_invoice_posting_is_refused_by_default(self):
        before, generation = self._payload(), self._generation()
        with self.assertRaises(ValueError) as ctx:
            self._delete()
        self.assertIn("invoice INV-1", str(ctx.exception))
        self.assertEqual((self._payload(), self._generation()), (before, generation))

    def test_delete_of_bill_payment_posting_is_refused_and_names_the_payment(self):
        _save_link(self.store, Link("BILL-9/PAY-1", "payment", "BILL-9", "PAY-1", str(uuid4()),
                                    OTHER_TXN, "2026-03-03"))
        with self.assertRaises(ValueError) as ctx:
            self._delete(transaction_id=OTHER_TXN)
        self.assertIn("payment PAY-1 on BILL-9", str(ctx.exception))
        self.assertIn("Nothing was written", str(ctx.exception))

    def test_owner_override_writes_the_change_and_records_the_link_break_in_the_audit_entry(self):
        receipt = self._edit(override_linked_documents=True)
        self.assertEqual(receipt.native_transaction_id, INVOICE_TXN)
        (entry,) = self._audit_entries()
        self.assertEqual(entry["action"], "edit")
        self.assertEqual(entry["linked_documents_broken"], [{
            "key": "INV-1", "kind": "AR", "doc_id": "INV-1", "payment_id": "",
            "native_transaction_id": INVOICE_TXN}])
        self.assertEqual(entry["after"]["description"], "Corrected")
        native = self.engine.inspect(self._payload(), self.store.read().metadata)
        self.assertIn("Corrected", [t["description"] for t in native.details["transactions"]])

    def test_owner_override_delete_records_the_broken_link(self):
        self._delete(override_linked_documents=True)
        (entry,) = self._audit_entries()
        self.assertEqual(entry["action"], "delete")
        self.assertEqual([link["key"] for link in entry["linked_documents_broken"]], ["INV-1"])

    def _link_rows(self):
        return load_state(self.store).get("arap_links") or []

    def test_override_marks_the_arap_link_row_broken_and_keeps_the_row(self):
        receipt = self._edit(override_linked_documents=True)
        (row,) = self._link_rows()
        self.assertEqual(row["key"], "INV-1")
        self.assertEqual(row["native_transaction_id"], INVOICE_TXN)
        self.assertEqual(row["broken_by"], receipt.command_id)
        (entry,) = self._audit_entries()
        self.assertEqual([link["key"] for link in entry["linked_documents_broken"]], ["INV-1"])

    def test_override_delete_marks_the_arap_link_row_broken(self):
        receipt = self._delete(override_linked_documents=True)
        (row,) = self._link_rows()
        self.assertEqual(row["broken_by"], receipt.command_id)

    def test_refused_change_leaves_the_arap_link_row_unbroken(self):
        with self.assertRaises(ValueError):
            self._edit()
        (row,) = self._link_rows()
        self.assertEqual(row.get("broken_by", ""), "")

    def test_a_broken_link_is_recorded_once_and_no_longer_blocks_later_changes(self):
        self._edit(override_linked_documents=True)
        second = self._delete()
        (row,) = self._link_rows()
        self.assertNotEqual(row["broken_by"], second.command_id)
        self.assertEqual(len(self._audit_entries()), 2)
        self.assertEqual(self._audit_entries()[1]["linked_documents_broken"], [])

    def test_unlinked_transaction_changes_without_override_and_audit_lists_no_broken_links(self):
        self._edit(transaction_id=OTHER_TXN)
        (entry,) = self._audit_entries()
        self.assertEqual(entry["linked_documents_broken"], [])

    def test_retry_of_an_override_with_the_same_content_returns_the_earlier_receipt(self):
        command_id = str(uuid4())
        first = self.service.edit_transaction(
            self.path, command_id=command_id, transaction_id=INVOICE_TXN, description="Corrected",
            posted_on="2026-03-02", splits=(SplitInput(BANK, "12.00"), SplitInput(INCOME, "-12.00")),
            reason=REASON, expected_generation=self._generation(), actor="synthetic-owner", approved=True,
            override_linked_documents=True)
        again = self.service.edit_transaction(
            self.path, command_id=command_id, transaction_id=INVOICE_TXN, description="Corrected",
            posted_on="2026-03-02", splits=(SplitInput(BANK, "12.00"), SplitInput(INCOME, "-12.00")),
            reason=REASON, expected_generation=first.generation, actor="synthetic-owner", approved=True,
            override_linked_documents=True)
        self.assertEqual(again.generation, first.generation)
        self.assertEqual(len(self._audit_entries()), 1)


if __name__ == "__main__":
    unittest.main()
