"""Desktop wiring for check designer, bank positive pay, vehicle evidence, statement corrections and AI keys."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest import mock
import io
import json
import tempfile
import unittest

from PySide6.QtWidgets import QApplication, QLineEdit, QComboBox, QPushButton

from aera import inventory, itemized_documents as documents, vehicle_records
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import ai_actions, check_service, entry_service, inventory_service, sample_company, services
from aera.ui.ai_page import AIPage
from aera.ui.banking import BankingPage
from aera.ui.checks_page import ChecksPage
from aera.ui.document_editor import ItemizedDocumentDialog
from aera.ui.receivables_pages import DocumentsPage
from aera.ui.shell import MainWindow
from aera.ui.worksheets import MileagePage
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="desktop-ui-new-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = ControlledLedgerEngine()
        self.win = MainWindow(self.folder / "config", engine=self.engine)
        self.addCleanup(self.win.close)
        self.ws = self.win.workspace = sample_company.create(self.folder / "T.aera", self.engine)


class CheckDesignerAndProfilesTests(Base):
    def test_designer_saves_layout_offsets_and_test_page_without_claiming_printer_alignment(self):
        page = ChecksPage(self.win)
        self.assertFalse(check_service.has_designer(self.ws))
        sample = self.folder / "test-page.pdf"
        layout = page.designer_requested(
            {"name": "Office stock", "offset_x": "2.5", "offset_y": "-1.5", "payee_x": "30"}, sample_path=sample)
        self.assertIsNotNone(layout)
        self.assertTrue(sample.read_bytes().startswith(b"%PDF"))
        self.assertFalse(check_service.has_designer(self.ws))  # a test page never saves
        self.assertIn("nothing was recorded", page.notice.text())
        self.assertIn("X 2.5 mm", page.notice.text())

        bad = page.designer_requested({"date_x": "999"})
        self.assertIsNone(bad)
        self.assertTrue(page.notice.text())

        saved = page.designer_requested(
            {"name": "Office stock", "offset_x": "2.5", "offset_y": "-1.5", "payee_x": "30"})
        self.assertEqual(saved.name, "Office stock")
        self.assertTrue(check_service.has_designer(self.ws))
        self.assertEqual(str(saved.offset_x_mm), "2.5")
        self.assertEqual(str(saved.offset_y_mm), "-1.5")
        again = check_service.designer_layout(self.ws)
        self.assertEqual(again.name, "Office stock")
        self.assertIn("Office stock", check_service.designer_library(self.ws).names())

        page.payee.setText("Designed Payee")
        page.amount.setText("12.50")
        page.memo.setText("designed test")
        target = self.folder / "designed-check.pdf"
        self.assertTrue(page.print_check(target), page.notice.text())
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertEqual(ChecksPage(self.win).table.rowCount(), 1)

    def test_user_defined_bank_profile_export_round_trip_and_delete(self):
        page = ChecksPage(self.win)
        page.payee.setText("Bank Export Payee")
        page.amount.setText("120.00")
        self.assertTrue(page.print_check(self.folder / "c.pdf"), page.notice.text())
        values = {"name": "Synthetic Bank CSV", "bank_name": "Synthetic Bank", "format": "delimited",
                  "delimiter": ",", "date_format": "%Y-%m-%d", "amount_places": "2", "amount_style": "decimal",
                  "void_mode": "status", "include_voids": "1", "issued_code": "I", "void_code": "V",
                  "column_header": "1", "fields": "check_number, issue_date, amount, status",
                  "headers": "Check,Date,Amount,Status", "widths": ",,,", "aligns": "left,left,right,left",
                  "header_lines": "BANKFILE", "trailer_template": "", "line_ending": "CRLF"}
        profile = page.bank_profile_requested(values)
        self.assertIsNotNone(profile)
        self.assertEqual(profile.name, "Synthetic Bank CSV")
        target = self.folder / "bank.csv"
        self.assertTrue(page.bank_profile_requested(export_path=target, name="Synthetic Bank CSV"))
        text = target.read_bytes().decode("utf-8")
        self.assertIn("BANKFILE", text)
        self.assertIn("120.00", text)
        self.assertIn("Synthetic Bank CSV", check_service.positive_pay_library(self.ws).names())
        bad = page.bank_profile_requested(dict(values, name=""))
        self.assertIsNone(bad)
        self.assertIn("Profile not saved", page.notice.text())
        page.bank_profile_requested(name="Synthetic Bank CSV", delete=True)
        self.assertEqual(check_service.positive_pay_library(self.ws).names(), ())


class StatementCorrectionUITests(Base):
    def setUp(self):
        super().setUp()
        from reportlab.lib.pagesizes import letter
        from reportlab.pdfgen import canvas
        ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        out = io.BytesIO()
        pdf = canvas.Canvas(out, pagesize=letter)
        pdf.drawString(72, 720, "Example Bank statement")
        pdf.drawString(72, 704, "01/20 OFFICE RENT 900.00- 1,295.50")
        pdf.showPage()
        pdf.save()
        services.import_bank_file(self.ws, out.getvalue(), "s.pdf", bank_account_id=ids["Operating bank"],
                                  granted_by="Alex", mapping={"year": "2026"})
        self.provider_id = next(line.provider_id for line in __import__("aera.bank_review", fromlist=["read_book"])
                                .read_book(CompanyStore(self.ws.path)).lines if line.provider_id.startswith("pdf:"))

    def test_viewer_reads_page_and_saves_a_reviewed_correction_with_history_not_ledger_change(self):
        before_postings = services.read_postings_for(self.ws)
        page = BankingPage(self.win)
        dialog = page.open_statement_page(self.provider_id, execute=False)
        self.addCleanup(dialog.close)
        dialog.read_page()
        self.assertIn("Page comparison", dialog.diagnostics_label.text())
        self.assertTrue(dialog.save_correction_button.isEnabled())
        dialog.correct_reason.setText("Page shows a different rent amount")
        dialog.correct_amount.setText("-950.00")
        result = dialog.save_correction()
        self.assertIsNotNone(result, dialog.notice.text())
        saved_notice = dialog.notice.text()
        self.assertEqual(dialog.line["amount"], "-950.00")
        self.assertIn("ledger was not changed", saved_notice.lower())
        self.assertIn("1 saved correction", dialog.history_label.text())
        self.assertIn("Ledger changed: no", dialog.history_label.text())
        self.assertEqual(services.read_postings_for(self.ws), before_postings)

        # Same values again are refused and nothing else is written.
        self.assertIsNone(dialog.save_correction("repeat"))
        self.assertIn("Not corrected", dialog.notice.text())
        self.assertEqual(len(__import__("aera.statement_review", fromlist=["review_history"])
                             .review_history(CompanyStore(self.ws.path), self.provider_id)), 1)
        # Reopening shows the saved history and lets a different correction be made with a reason.
        again = page.open_statement_page(self.provider_id, execute=False)
        self.addCleanup(again.close)
        self.assertIn("1 saved correction", again.history_label.text())
        again.correct_amount.setText("-900.00")
        self.assertIsNone(again.save_correction(""))
        self.assertIn("reason", again.notice.text().lower())
        self.assertIn("ledger was not changed", saved_notice.lower())
        # A saved line that does not match any line on the page does not borrow the first row.
        again.line = {"date": "1999-01-01", "description": "No such statement row", "amount": "12345.67"}
        self.assertIsNone(again._statement_line_for_page())


class ItemizedReturnAndReversalUITests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="desktop-ui-itemized-")
        self.addCleanup(self.folder.cleanup)
        self.engine = ControlledLedgerEngine()
        self.path = Path(self.folder.name) / "Return.aera"
        CompanyService(self.engine).create(self.path, name="Synthetic Returns Co")
        self.ws = services.open_company(self.path, self.engine)
        self.win = MainWindow(Path(self.folder.name) / "config", engine=self.engine)
        self.addCleanup(self.win.close)
        self.win.workspace = self.ws
        self.store = CompanyStore(self.path)
        self.customer = services.save_party(self.ws, {"kind": "customer", "name": "Return Customer"})["id"]
        ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        parent = next(a["account_id"] for a in load_state(self.store)["chart"]["accounts"] if a["name"] == "Assets")
        services.change_account(self.ws, "create", name="Inventory asset", account_type="ASSET",
                                parent_id=parent, code="1150", description="", placeholder=False)
        ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        self.ids, self.sales = ids, ids["Sales"]
        inventory_service.save_accounts(self.ws, {
            "inventory": ids["Inventory asset"], "cogs": ids["Operating expenses"], "sales": ids["Sales"],
            "adjustment": ids["Office and administration"], "payable": ids["Accounts payable"],
            "receivable": ids["Accounts receivable"], "bank": ids["Operating bank"]})
        inventory_service.save_records(self.ws, [inventory.InventoryItem("RET-1", "Returnable item")],
                                       [inventory.Movement("PUR-1", "RET-1", date(2025, 1, 15), "purchase",
                                                           "10", "20.00")])
        inventory_service.post_movement(self.ws, "PUR-1")
        self.page = DocumentsPage(self.win)

    def make_posted(self, number, day="2026-03-01"):
        dialog = ItemizedDocumentDialog(self.ws, self.page, kind="AR")
        dialog.party.setCurrentIndex(dialog.party.findData(self.customer))
        dialog.document_number.setText(number)
        dialog.date.setText(day)
        dialog.add_line("Returnable sold", "2", "100.00", self.sales, item_id="RET-1")
        doc_id = dialog.approve()
        self.assertIsNotNone(doc_id, dialog.notice.text())
        self.page.refresh()
        link = services.post_document(self.ws, doc_id)
        self.page.refresh()
        for row in range(self.page.table.rowCount()):
            if self.page.table.item(row, 0).text() == doc_id:
                self.page.table.selectRow(row)
                break
        return doc_id, link

    def test_partial_item_credit_returns_stock_and_posted_document_reversal_is_offered(self):
        doc_id, _link = self.make_posted("INV-RET-1")
        self.page.pay_amount.setText("100.00")
        self.page.pay_date.setText("2026-03-10")
        self.page.return_quantities.setText("1:1")
        self.page.record_credit()
        self.assertIn("recorded and posted", self.page.pay_notice.text())
        row = next(d for d in services.list_documents(self.ws) if d["id"] == doc_id)
        self.assertEqual((row["balance"], row["status"]), ("100.00", "partial"))

        # Invalid return text is refused before any service call.
        self.page.return_quantities.setText("1")
        self.page.pay_amount.setText("10.00")
        self.page.record_credit()
        self.assertIn("line:quantity", self.page.pay_notice.text())

        doc2, _ = self.make_posted("INV-RET-2", "2026-03-15")
        record = self.page.do_void(doc2, "wrong party")
        self.assertIsNotNone(record, self.page.itemized_notice.text())
        self.assertIn("voided", self.page.itemized_notice.text())
        self.assertNotIn(doc2, [d["id"] for d in services.list_documents(self.ws)])


class VehicleEvidenceUITests(Base):
    def setUp(self):
        super().setUp()
        self.page = MileagePage(self.win)
        self.page.grids["years"].selectRow(0)

    def _evidence_file(self, name, text):
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_evidence_expense_compare_claim_tieout_and_exports_preserve_new_keys(self):
        e1 = self.page.add_evidence_file(self._evidence_file("t1.txt", "odometer 1"), "odometer_photo", trip_id="T1")
        e2 = self.page.add_evidence_file(self._evidence_file("t2.txt", "odometer 2"), "odometer_photo", trip_id="T2")
        self.assertIsNotNone(e1, self.page.notice.text())
        self.assertIsNotNone(e2, self.page.notice.text())
        self.assertEqual(self.page.verify_evidence(), 2)
        self.assertIn("hashes match", self.page.notice.text())

        self.assertTrue(self.page.save(), self.page.notice.text())
        saved = load_state(CompanyStore(self.ws.path))["mileage"]
        self.assertEqual(len(saved["evidence"]), 2)
        self.assertIn("Evidence, expenses and deduction claims were kept", self.page.notice.text())

        expense = self.page.add_expense_row("VAN", "2026-02-10", "25.00", "Operating expenses", "fuel")
        self.assertIsNotNone(expense, self.page.notice.text())
        self.assertEqual(len(load_state(CompanyStore(self.ws.path))["mileage"]["expenses"]), 1)

        compared = self.page.compare_selected()
        self.assertIsNotNone(compared, self.page.notice.text())
        self.assertIn("higher:", self.page.notice.text())

        tied = self.page.tie_out_selected()
        self.assertIsNotNone(tied, self.page.notice.text())
        self.assertFalse(tied["ties"])
        self.assertIn("does not tie out", self.page.notice.text())

        csv_path = self.folder / "vehicle.csv"
        pdf_path = self.folder / "vehicle.pdf"
        self.assertIsNotNone(self.page.export_report("csv", csv_path), self.page.notice.text())
        self.assertIsNotNone(self.page.export_report("pdf", pdf_path), self.page.notice.text())
        text = csv_path.read_text(encoding="utf-8")
        self.assertIn("t1.txt", text)
        self.assertIn(e1["sha256"], text)
        self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF"))

        claim = self.page.claim_selected("mileage")
        self.assertIsNotNone(claim, self.page.notice.text())
        self.assertEqual(claim["method"], "mileage")
        self.assertIsNone(self.page.claim_selected("actual"))
        self.assertIn("already uses", self.page.notice.text())
        # Saving worksheet rows again must still keep the evidence, expense and claim keys.
        self.assertTrue(self.page.save(), self.page.notice.text())
        kept = load_state(CompanyStore(self.ws.path))["mileage"]
        self.assertEqual(len(kept["evidence"]), 2)
        self.assertEqual(len(kept["expenses"]), 1)
        self.assertEqual(len(kept["claims"]), 1)


class AIPageProviderTests(Base):
    def setUp(self):
        super().setUp()
        self.cred = self.folder / "llm-credentials.json"
        patcher = mock.patch.dict(os.environ, {"AERA_LLM_CREDENTIALS": str(self.cred)}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_provider_and_api_key_are_saved_outside_company_file_and_forgotten(self):
        page = AIPage(self.win)
        page.provider.setCurrentIndex(page.provider.findData("openai"))
        page.url.setText("https://atlas.example/v1")
        page.model.setText("atlas-model")
        page.api_key.setText("synthetic-secret-key-123")
        page._store_settings("https://atlas.example/v1", "atlas-model", "openai")
        saved = services.ai_settings(self.ws)
        self.assertEqual((saved["provider"], saved["url"], saved["model"]),
                         ("openai", "https://atlas.example/v1", "atlas-model"))
        self.assertEqual(page.api_key.text(), "")
        self.assertIn("stored", page.key_status.text().lower())
        company_bytes = Path(self.ws.path).read_bytes()
        self.assertNotIn(b"synthetic-secret-key-123", company_bytes)
        self.assertTrue(self.cred.exists())
        self.assertIn("synthetic-secret-key-123", self.cred.read_text(encoding="utf-8"))
        self.assertTrue(page.forget_key())
        self.assertIn("removed", page.key_status.text().lower())
        self.assertNotIn("synthetic-secret-key-123", self.cred.read_text(encoding="utf-8"))
        before = services.ai_settings(self.ws)
        with self.assertRaisesRegex(ValueError, "credentials"):
            services.save_ai_settings(self.ws, "https://owner:secret@atlas.example/v1", "atlas-model",
                                      provider="openai", api_key="synthetic-should-not-save")
        self.assertEqual(services.ai_settings(self.ws), before)
        self.assertNotIn("synthetic-should-not-save", self.cred.read_text(encoding="utf-8"))

    def test_new_actions_are_displayed_and_approved_once(self):
        page = AIPage(self.win)
        proposal = {"action": "post_journal", "params": {
            "date": "2026-03-01", "description": "AI journal proposal",
            "splits": [{"account": "Operating bank", "amount": "10.00", "memo": "test"},
                       {"account": "Sales", "amount": "-10.00", "memo": "test"}]},
            "reason": "synthetic test"}
        page.paste(json.dumps({"items": [proposal]}))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertIn("balanced journal", page.table.item(0, 0).text())
        before = len(services.read_accounts(self.ws)["postings"])
        page.table.selectRow(0)
        page.approve_selected()
        self.assertEqual(len(services.read_accounts(self.ws)["postings"]), before + 1)


class LargeTextAndKeyboardTests(Base):
    def test_primary_actions_stay_available_at_200_percent_text_scale(self):
        app = QApplication.instance()
        original = app.font()
        bigger = app.font()
        bigger.setPointSize(max(1, int(original.pointSize() * 2)))
        app.setFont(bigger)
        self.addCleanup(lambda: app.setFont(original))
        for factory in (lambda: ChecksPage(self.win), lambda: MileagePage(self.win),
                        lambda: AIPage(self.win), lambda: DocumentsPage(self.win)):
            page = factory()
            page.resize(1100, 760)
            page.show()
            APP.processEvents()
            buttons = [b for b in page.findChildren(QPushButton) if b.isVisible() and b.text()]
            self.assertTrue(buttons)
            for button in buttons:
                self.assertGreater(button.width(), 0)
                self.assertGreater(button.height(), 0)
                self.assertTrue(button.accessibleName() or button.text())
            from PySide6.QtWidgets import QLabel
            buddies = {label.buddy() for label in page.findChildren(QLabel) if label.buddy()}
            for widget in page.findChildren(QLineEdit) + page.findChildren(QComboBox):
                if not widget.isVisible():
                    continue
                combo_edit = isinstance(widget, QLineEdit) and isinstance(widget.parent(), QComboBox)
                self.assertTrue(combo_edit or widget.accessibleName() or widget in buddies,
                                f"{type(page).__name__}: unnamed {type(widget).__name__}")
            page.close()
            page.deleteLater()

    def test_tab_order_reaches_the_named_actions_without_a_mouse(self):
        page = AIPage(self.win)
        page.resize(1100, 760)
        page.show()
        APP.processEvents()
        seen, widget = set(), page.nextInFocusChain()
        for _ in range(80):
            if widget is None or widget is page:
                break
            if widget.isVisible() and widget.focusPolicy() & 0x1:
                seen.add(widget)
            widget = widget.nextInFocusChain()
        self.assertTrue(any(isinstance(item, QPushButton) and item.text() == "Ask" for item in seen))
        self.assertTrue(any(item is page.api_key for item in seen))
        page.close()


if __name__ == "__main__":
    unittest.main()
