from uuid import uuid4

import test_itemized_inventory as base

from aera import party_book
from aera.company_records import load_state
from aera.ui import services


class BackupWithholdingTests(base.ItemizedInventoryBase):
    def test_bill_payment_is_split_and_reported_for_form_945(self):
        bill = services.create_document(self.ws, "AP", self.vendor, "1000.00", "2026-03-01")
        chart = {a["name"]: a["account_id"] for a in load_state(self.store)["chart"]["accounts"]}
        held = self.ws.service.create_account(
            self.path, command_id=str(uuid4()), name="Backup withholding payable", account_type="LIABILITY",
            parent_id=chart["Liabilities"], code="2150", expected_generation=self.store.read().generation,
            actor="synthetic-test", approved=True).native_transaction_id
        self.assertIn(held, [a for a, _n in services.liability_accounts(self.ws)])
        with self.assertRaisesRegex(party_book.RecordError, "liability account"):
            services.pay_bill_with_backup_withholding(self.ws, bill, "1000", "2026-03-10", "nope")
        net_id, held_id = services.pay_bill_with_backup_withholding(self.ws, bill, "1000", "2026-03-10", held)
        payments = {p[0]: p[1] for p in services.document_payments(self.ws, bill)}
        self.assertEqual((payments[net_id], payments[held_id]), ("760.00", "240.00"))
        rows = services.backup_withholding_report(self.ws, "2026-01-01", "2026-12-31").rows
        self.assertEqual(rows[-1][2], "240.00")
        services.post_document(self.ws, bill, actor="Test")
        services.post_payment(self.ws, bill, held_id, actor="Test")
        self.assertIn([held, "-240.00"], [list(split) for split in self.postings()[-1]["splits"]])
