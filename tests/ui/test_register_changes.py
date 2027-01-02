"""Register Edit and Delete on a posted transaction row. Offscreen Qt with a labelled controlled double (not GnuCash):
the double keeps accounts and transactions as JSON and implements post, edit and delete. Synthetic data only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QTableWidget

from aera.arap_posting import Link, _save_link
from aera.company import CompanyService
from aera.company_records import load_state
from aera.engine import NativeResult
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.ui.register import PostingChangeDialog, RegisterPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
ROOT = "c" * 32
REASON = "Synthetic reason"


class RegisterLedgerDouble(DemoEngine):
    """Controlled test double: JSON payload with a chart and transactions. It is NOT GnuCash and not a ledger."""

    @staticmethod
    def _load(payload):
        return json.loads(payload.decode("utf-8"))

    @staticmethod
    def _dump(state):
        return json.dumps(state, sort_keys=True).encode("utf-8")

    @staticmethod
    def _accounts():
        return [{"id": ROOT, "name": "Root", "code": "", "type": "ROOT", "parent_id": None, "placeholder": True},
                {"id": BANK, "name": "Checking", "code": "1000", "type": "BANK", "parent_id": ROOT,
                 "placeholder": False},
                {"id": INCOME, "name": "Sales", "code": "4000", "type": "INCOME", "parent_id": ROOT,
                 "placeholder": False}]

    def _result(self, state, metadata, transaction_id=None):
        details = {"accounts": self._accounts(), "transactions": state["transactions"]}
        return NativeResult(self._dump(state), self.view(metadata), transaction_id, details)

    def create(self, profile, template):
        return self._result({"transactions": []}, asdict_company(profile))

    def inspect(self, payload, metadata):
        return self._result(self._load(payload), metadata)

    @staticmethod
    def _splits(posting):
        return [{"id": uuid4().hex, "account_id": s.account_id, "value": {"num": s.value_minor, "denom": 100},
                 "memo": s.memo, "reconcile": "n", "reconciled_at": ""} for s in posting.splits]

    def post(self, payload, metadata, posting):
        state = self._load(payload)
        txn_id = uuid4().hex
        state["transactions"].append({"id": txn_id, "posted_on": posting.posted_on.isoformat(),
                                      "description": posting.description, "splits": self._splits(posting)})
        return self._result(state, metadata, txn_id)

    def edit_transaction(self, payload, metadata, transaction_id, posting, *, override_reconciled):
        state = self._load(payload)
        state["transactions"] = [
            {"id": transaction_id, "posted_on": posting.posted_on.isoformat(), "description": posting.description,
             "splits": self._splits(posting)} if t["id"] == transaction_id else t
            for t in state["transactions"]]
        return self._result(state, metadata)

    def delete_transaction(self, payload, metadata, transaction_id, *, override_reconciled):
        state = self._load(payload)
        state["transactions"] = [t for t in state["transactions"] if t["id"] != transaction_id]
        return self._result(state, metadata)


def asdict_company(profile):
    return {"company_id": profile.company_id, "currency": profile.currency, "name": profile.name}


def _fill(description=None, posted_on=None, reason=REASON):
    """Stands in for the user: fills the dialog fields and accepts it."""
    def run(dialog):
        if description is not None and dialog.description is not None:
            dialog.description.setText(description)
        if posted_on is not None and dialog.posted_on is not None:
            dialog.posted_on.setText(posted_on)
        dialog.reason.setText(reason)
        dialog._accept()
        return dialog.result()
    return run


class RegisterChangeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "register.aera"
        self.engine = RegisterLedgerDouble()
        service = CompanyService(self.engine)
        service.create(self.path, name="Synthetic Register")
        self.store = CompanyStore(self.path)
        company_id = self.store.read().metadata["company_id"]
        self.command_id = str(uuid4())
        post_and_record(service, self.path, PostingCommand(
            self.command_id, company_id, "2026-03-02", "USD", "Synthetic receipt",
            (SplitInput(BANK, "10.00"), SplitInput(INCOME, "-10.00"))), actor="synthetic-test")
        self.native_id = read_postings(self.store)[0]["native_transaction_id"]
        self.win = MainWindow(Path(self.folder.name), engine=self.engine)
        self.addCleanup(self.win.close)
        self.win.open_company_path(self.path)
        self.win.open_page("transactions")
        self.page = self.win.tabs.currentWidget()
        self.assertIsInstance(self.page, RegisterPage)
        self.page.select_account(BANK)
        self.page.refresh()

    def _select_first_row(self):
        self.page.table.setCurrentCell(0, 0)
        self.page.table.selectRow(0)

    def _native_descriptions(self):
        native = self.engine.inspect(self.store.read().native_payload, self.store.read().metadata)
        return [t["description"] for t in native.details["transactions"]]

    def test_edit_prompts_for_a_reason_and_refreshes_the_register_on_success(self):
        self._select_first_row()
        with patch.object(PostingChangeDialog, "exec", new=_fill("Corrected receipt", "2026-03-03", "Synthetic correction")):
            self.page._on_edit()
        self.assertEqual(self.page.row_error.text(), "Entry changed. The change and its reason are in the audit history.")
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 2).text(), "Corrected receipt")
        self.assertEqual(self.page.table.item(0, 0).text(), "2026-03-03")
        self.assertEqual(self._native_descriptions(), ["Corrected receipt"])
        (entry,) = load_state(self.store)["audit"]
        self.assertEqual((entry["action"], entry["reason"]), ("edit", "Synthetic correction"))

    def test_edit_reason_is_required_and_the_dialog_stays_open(self):
        dialog = PostingChangeDialog("Edit posted entry", description="Synthetic receipt", posted_on="2026-03-02")
        dialog.reason.setText("   ")
        dialog._accept()
        self.assertNotEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("A reason is required", dialog.error.text())
        dialog.close()

    def test_edit_refused_for_a_linked_invoice_shows_the_service_message_and_writes_nothing(self):
        _save_link(self.store, Link("INV-1", "AR", "INV-1", "", str(uuid4()), self.native_id, "2026-03-02"))
        before = self.store.read().generation
        self._select_first_row()
        with patch.object(PostingChangeDialog, "exec", new=_fill("Corrected receipt", None)):
            self.page._on_edit()
        self.assertIn("invoice INV-1", self.page.row_error.text())
        self.assertIn("Nothing was written", self.page.row_error.text())
        self.assertEqual(self.store.read().generation, before)
        self.assertEqual(self._native_descriptions(), ["Synthetic receipt"])
        self.assertEqual(self.page.table.item(0, 2).text(), "Synthetic receipt")

    def test_delete_prompts_for_a_reason_and_removes_the_row_on_success(self):
        self._select_first_row()
        with patch.object(PostingChangeDialog, "exec", new=_fill(reason="Synthetic duplicate")):
            self.page._on_delete()
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertEqual(self._native_descriptions(), [])
        self.assertEqual(read_postings(self.store), [])
        (entry,) = load_state(self.store)["audit"]
        self.assertEqual((entry["action"], entry["reason"]), ("delete", "Synthetic duplicate"))

    def test_delete_refused_for_a_linked_invoice_shows_the_service_message(self):
        _save_link(self.store, Link("INV-1", "AR", "INV-1", "", str(uuid4()), self.native_id, "2026-03-02"))
        self._select_first_row()
        with patch.object(PostingChangeDialog, "exec", new=_fill()):
            self.page._on_delete()
        self.assertIn("invoice INV-1", self.page.row_error.text())
        self.assertIn("Nothing was written", self.page.row_error.text())
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self._native_descriptions(), ["Synthetic receipt"])

    def test_delete_without_a_reason_is_not_accepted(self):
        self._select_first_row()
        with patch.object(PostingChangeDialog, "exec", new=_fill(reason="")):
            self.page._on_delete()
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(load_state(self.store).get("audit"), [])

    def test_demo_register_refuses_edit_and_delete_with_the_demo_label_and_no_prompt(self):
        self.win.load_demo_company()
        self.win.open_page("transactions")
        self.page = self.win.tabs.currentWidget()
        self.page.select_account(BANK)
        self.page.refresh()
        self.page.table.setCurrentCell(0, 0)
        with patch.object(PostingChangeDialog, "exec", side_effect=AssertionError("no prompt for demo")):
            self.page._on_edit()
            self.assertTrue(self.page.row_error.text().startswith("[DEMO] "))
            self.page._on_delete()
            self.assertTrue(self.page.row_error.text().startswith("[DEMO] "))
        self.assertEqual(self.page.table.rowCount(), 2)

    def test_job_and_fund_are_set_on_the_selected_entry(self):
        from aera.ui import services
        self._select_first_row()
        self.page._on_tags({"job": "Kitchen", "fund": "GEN"})
        self.assertIn("Saved.", self.page.notice.text())
        (posting,) = [p for p in services.tagged_postings(self.win.workspace) if p.get("tags")]
        self.assertEqual(posting["tags"], {"job": "Kitchen", "fund": "GEN"})
        self.page._on_tags({"job": "[bad]"})
        self.assertIn("square brackets", self.page.row_error.text())

    def test_the_form_sets_tags_on_single_lines(self):
        from decimal import Decimal as D
        from aera.ui import book_links, entry_service, services
        ws = self.win.workspace
        rows = entry_service.accounts(ws)
        income = next(i for i, _n, k in rows if k == "INCOME")
        bank = self.page.account.currentData()
        entry_service.post_command(ws, entry_service.new_split_command(ws, "2031-01-02", "Hardware store", [
            (income, D("-6.00"), ""), (income, D("-4.00"), ""), (bank, D("10.00"), "")]))
        self.page.refresh()
        row = next(r for r in range(self.page.table.rowCount())
                   if self.page.table.item(r, 2).text() == "Hardware store")
        self.page.table.setCurrentCell(row, 0)

        def fill(dialog):
            lines = dialog.findChild(QTableWidget)
            self.assertEqual(lines.rowCount(), 2)
            self.assertFalse(lines.item(0, 0).flags() & Qt.ItemIsEditable)
            lines.item(1, 7).setText("GEN")  # account, amount, then job to fund
            return QDialog.Accepted
        with patch.object(QDialog, "exec", fill):
            self.page._on_tags()
        self.assertIn("Saved.", self.page.notice.text())
        self.assertEqual(book_links.fund_amounts(ws), [("GEN", D("4.00"))])

    def test_a_kind_of_tag_is_added_used_and_reported(self):
        from aera.ui import services
        from aera.ui.register import TagKindsDialog
        ws = self.win.workspace
        dialog = TagKindsDialog(ws)
        self.addCleanup(dialog.deleteLater)
        dialog._try(dialog.rename)
        self.assertIn("Select a kind", dialog.message.text())
        dialog.name.setText("Truck")
        dialog._try(dialog.add)
        self.assertEqual(dialog.list.item(0).text(), "Truck")
        dialog.name.setText("Vehicle")
        dialog._try(dialog.rename)
        self._select_first_row()
        self.page._on_tags({"tag1": "Ford"})
        self.assertIn("Saved.", self.page.notice.text())
        self.win.open_page("reports")
        reports = self.win.tabs.currentWidget()
        reports.kind.setCurrentIndex(reports.kind.findData("by_tag1"))
        self.assertFalse(reports.columns.isEnabled())
        reports.run()
        self.assertTrue(reports._result.title.startswith("Profit and Loss by Vehicle"))
        dialog._try(dialog.toggle)
        self.assertEqual(dialog.list.item(0).text(), "Vehicle (not in use)")
        self.assertNotIn("tag1", dict(services.tag_kinds(ws)))


if __name__ == "__main__":
    unittest.main()
