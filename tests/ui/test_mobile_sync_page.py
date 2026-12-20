"""Mobile sync page. Offscreen Qt with a labelled controlled double (not GnuCash). Synthetic data only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import tempfile
import unittest
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from aera.company import CompanyService
from aera.engine import NativeResult
from aera.models import PostingCommand, SplitInput
from aera.party_book import create_document, record_payment, save_party
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, run_payroll
from aera.postings import post_and_record
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.mobile_sync_page import MobileSyncPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
ROOT = "c" * 32
ACCOUNTS = (
    {"id": ROOT, "name": "Root", "code": "", "type": "ROOT", "parent_id": None, "placeholder": True},
    {"id": BANK, "name": "Checking", "code": "1000", "type": "BANK", "parent_id": ROOT, "placeholder": False},
    {"id": INCOME, "name": "Sales", "code": "4000", "type": "INCOME", "parent_id": ROOT, "placeholder": False},
)


class LedgerDouble(DemoEngine):
    """Controlled test double: JSON list of transactions. It is NOT GnuCash."""

    @staticmethod
    def _load(payload):
        return json.loads(payload.decode("utf-8"))["transactions"]

    @staticmethod
    def _bytes(transactions):
        return json.dumps({"transactions": transactions}, sort_keys=True).encode("utf-8")

    def _result(self, transactions, metadata, transaction_id=None):
        details = {"accounts": [dict(a) for a in ACCOUNTS], "transactions": transactions}
        return NativeResult(self._bytes(transactions), self.view(metadata), transaction_id, details)

    def create(self, profile, template):
        return self._result([], asdict(profile))

    def inspect(self, payload, metadata):
        return self._result(self._load(payload), metadata)

    def post(self, payload, metadata, posting):
        rows = self._load(payload)
        txn_id = uuid4().hex
        rows.append({"id": txn_id, "posted_on": posting.posted_on.isoformat(), "description": posting.description,
                     "splits": [{"id": uuid4().hex, "account_id": s.account_id,
                                 "value": {"num": s.value_minor, "denom": 100}, "memo": s.memo,
                                 "reconcile": "n", "reconciled_at": ""} for s in posting.splits]})
        return self._result(rows, metadata, txn_id)

    def edit_transaction(self, payload, metadata, transaction_id, posting, *, override_reconciled):
        rows = [{"id": transaction_id, "posted_on": posting.posted_on.isoformat(), "description": posting.description,
                 "splits": [{"id": uuid4().hex, "account_id": s.account_id,
                             "value": {"num": s.value_minor, "denom": 100}, "memo": s.memo,
                             "reconcile": "n", "reconciled_at": ""} for s in posting.splits]}
                if t["id"] == transaction_id else t for t in self._load(payload)]
        return self._result(rows, metadata)

    def delete_transaction(self, payload, metadata, transaction_id, *, override_reconciled):
        rows = [t for t in self._load(payload) if t["id"] != transaction_id]
        return self._result(rows, metadata)


class MobileSyncPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "mobile-sync.aera"
        self.engine = LedgerDouble()
        service = CompanyService(self.engine)
        service.create(self.path, name="Synthetic Mobile Sync")
        store = CompanyStore(self.path)
        company_id = store.read().metadata["company_id"]
        self.receipt = post_and_record(service, self.path, PostingCommand(
            str(uuid4()), company_id, "2026-03-02", "USD", "Synthetic sale",
            (SplitInput(BANK, "10.00"), SplitInput(INCOME, "-10.00"))), actor="synthetic-test")
        self.txn_id = self.receipt.native_transaction_id
        self.win = MainWindow(Path(self.folder.name) / "config", engine=self.engine)
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.open_company_path(self.path)
        return MobileSyncPage(self.win)

    def test_no_company_messages(self):
        page = MobileSyncPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        self.assertIsNone(page.do_export(Path(self.folder.name) / "x.json"))
        self.assertIsNone(page.do_import(Path(self.folder.name) / "x.json"))

    def test_export_then_import_shows_changes(self):
        page = self._page()
        self.assertEqual(page.table.rowCount(), 1)
        self.assertIn("Transactions: 1. Accounts: 2.", page.summary.text())
        target = Path(self.folder.name) / "sync.json"
        pack = page.do_export(target)
        self.assertIsNotNone(pack)
        self.assertTrue(target.is_file())
        self.assertIn("Sync file exported", page.notice.text())
        self.assertIn("Saved exports: 1", page.summary.text())
        # Simulate the phone editing the file.
        data = json.loads(target.read_text(encoding="utf-8"))
        data["base_revision"] = data["revision"]
        data["transactions"][0]["description"] = "Edited on phone"
        data["transactions"].append({"id": "m-1", "date": "2026-03-04", "number": "",
                                     "description": "Phone new", "splits": [
                                         {"account_id": BANK, "amount": "4.00", "memo": ""},
                                         {"account_id": INCOME, "amount": "-4.00", "memo": ""}]})
        target.write_text(json.dumps(data), encoding="utf-8")
        result = page.do_import(target)
        self.assertIsNotNone(result)
        self.assertIn("posted 1, updated 1, deleted 0", page.notice.text())
        self.assertEqual(page.table.rowCount(), 2)
        descriptions = [page.table.item(r, 2).text() for r in range(2)]
        self.assertEqual(descriptions, ["Edited on phone", "Phone new"])
        self.assertIn("posted 1, updated 1, deleted 0", page.summary.text())

    def test_read_only_data_is_exported_and_tamper_is_refused(self):
        page = self._page()
        store = CompanyStore(self.path)
        customer = save_party(store, {"kind": "customer", "name": "Synthetic Customer",
                                      "address": "1 Main St", "email": "", "phone": "",
                                      "default_terms": ""})["id"]
        vendor = save_party(store, {"kind": "vendor", "name": "Synthetic Vendor",
                                    "address": "9 Vendor Way", "email": "", "phone": "",
                                    "default_terms": ""})["id"]
        invoice = create_document(store, "AR", customer, "500.00", "2026-01-05")
        record_payment(store, invoice, "300.00", "2026-03-10")
        create_document(store, "AP", vendor, "400.00", "2026-01-06")
        w4 = W4Inputs(step2_box=False, step3=Decimal("0"), step4a=Decimal("0"),
                      step4b=Decimal("0"), step4c=Decimal("0"))
        employee = EmployeeInput(employee_id="E-1", name="Synthetic E-1", state="TX",
                                 filing_status="single", pay_periods=26, regular_hours=None,
                                 overtime_hours=Decimal("0"), hourly_rate=None,
                                 salary=Decimal("2000.00"), overtime_threshold=Decimal("40"),
                                 overtime_multiplier=Decimal("1.5"), w4=w4, pretax=(), posttax=(),
                                 prior_ss=Decimal("0"), prior_medicare=Decimal("0"),
                                 prior_futa=Decimal("0"))
        save_pay_run(store, run_payroll("RUN-1", date(2026, 2, 15), [employee], "Preparer", 2026,
                                        StateRules()))
        page.refresh()
        self.assertIn("Invoices: 1. Bills: 1. Pay runs: 1.", page.summary.text())
        target = Path(self.folder.name) / "readonly.json"
        self.assertIsNotNone(page.do_export(target))
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["invoices"][0]["balance"], "200.00")
        self.assertEqual(data["bills"][0]["total"], "400.00")
        self.assertEqual(data["payroll"][0]["id"], "RUN-1")
        data["base_revision"] = data["revision"]
        data["invoices"][0]["total"] = "999.00"
        target.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(page.do_import(target))
        self.assertIn("Read-only Aera data changed on the phone: invoices.", page.notice.text())
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 2).text(), "Synthetic sale")

    def test_conflict_shows_message_and_changes_nothing(self):
        page = self._page()
        target = Path(self.folder.name) / "sync.json"
        page.do_export(target)
        data = json.loads(target.read_text(encoding="utf-8"))
        data["base_revision"] = data["revision"]
        data["transactions"][0]["description"] = "Phone edit"
        target.write_text(json.dumps(data), encoding="utf-8")
        # A shove in the store: edit the same transaction on the desktop through the service.
        from aera.company import CompanyService as CS
        from aera.storage import CompanyStore as Store
        store = Store(self.path)
        CS(self.engine).edit_transaction(
            self.path, command_id=str(uuid4()), transaction_id=self.txn_id, description="Desktop edit",
            posted_on="2026-03-02", splits=(SplitInput(BANK, "10.00"), SplitInput(INCOME, "-10.00")),
            reason="Desktop change", expected_generation=store.read().generation, actor="synthetic-owner",
            approved=True)
        self.assertIsNone(page.do_import(target))
        self.assertIn("Nothing was changed", page.notice.text())
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 2).text(), "Desktop edit")

    def test_bad_file_and_demo_import_are_refused(self):
        page = self._page()
        bad = Path(self.folder.name) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertIsNone(page.do_import(bad))
        self.assertIn("not imported", page.notice.text())
        self.win.load_demo_company()
        page = MobileSyncPage(self.win)
        target = Path(self.folder.name) / "demo.json"
        pack = page.do_export(target)
        self.assertIsNotNone(pack)
        self.assertIsNone(page.do_import(target))
        self.assertTrue(page.notice.text().startswith("[DEMO]"))
        self.assertIn("Nothing was changed", page.notice.text())


if __name__ == "__main__":
    unittest.main()
