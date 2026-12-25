"""Itemized invoice and bill editor screens and printable preview. Synthetic data only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
from pathlib import Path
import tempfile
import unittest

from PySide6.QtWidgets import QApplication, QDialog

from aera import inventory, itemized_documents as documents
from aera.company import CompanyService
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import entry_service, inventory_service, services
from aera.ui.document_editor import DocumentPreviewDialog, ItemizedDocumentDialog
from aera.ui.receivables_pages import DocumentsPage
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class DocumentEditorTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.engine = ControlledLedgerEngine()
        self.path = Path(self.folder.name) / "Screen.aera"
        CompanyService(self.engine).create(self.path, name="Synthetic Screen Co")
        self.ws = services.open_company(self.path, self.engine)
        self.win = MainWindow(Path(self.folder.name) / "config", engine=self.engine)
        self.addCleanup(self.win.close)
        self.win.workspace = self.ws
        self.store = CompanyStore(self.path)
        self.customer = services.save_party(self.ws, {"kind": "customer", "name": "Synthetic Customer",
                                                      "address": "1 Test Way", "default_terms": "Net 30"})["id"]
        self.vendor = services.save_party(self.ws, {"kind": "vendor", "name": "Synthetic Vendor"})["id"]
        parent = next(a["account_id"] for a in load_state(self.store)["chart"]["accounts"]
                      if a["name"] == "Liabilities")
        services.change_account(self.ws, "create", name="Sales tax payable", account_type="LIABILITY",
                                parent_id=parent, code="2300", description="", placeholder=False)
        assets_parent = next(a["account_id"] for a in load_state(self.store)["chart"]["accounts"]
                             if a["name"] == "Assets")
        services.change_account(self.ws, "create", name="Inventory asset", account_type="ASSET",
                                parent_id=assets_parent, code="1150", description="", placeholder=False)
        ids = {name: identity for identity, name, _kind in entry_service.accounts(self.ws)}
        self.sales = ids["Sales"]
        self.other = ids["Other income"]
        self.materials = ids["Operating expenses"]
        self.office = ids["Office and administration"]
        self.tax = ids["Sales tax payable"]
        self.inventory_account = ids["Inventory asset"]
        inventory_service.save_accounts(self.ws, {
            "inventory": self.inventory_account, "cogs": self.materials, "sales": self.sales,
            "adjustment": self.office, "payable": ids["Accounts payable"],
            "receivable": ids["Accounts receivable"], "bank": ids["Operating bank"]})
        # One real inventory item and a posted purchase so the linked invoice line can post COGS.
        inventory_service.save_records(self.ws, [inventory.InventoryItem("TRN-1", "Training materials")],
                                       [inventory.Movement("PUR-1", "TRN-1", date(2026, 1, 15), "purchase",
                                                           "5", "20.00")])
        inventory_service.post_movement(self.ws, "PUR-1")

    def fill_invoice(self, dialog, *, number="INV-7001"):
        dialog.party.setCurrentIndex(dialog.party.findData(self.customer))
        dialog.document_number.setText(number)
        dialog.date.setText("2026-03-01")
        dialog.due_date.setText("2026-03-31")
        dialog.terms.setText("Net 30")
        dialog.discount.setText("10.00")
        dialog.tax_rate.setText("8.25")
        dialog.tax_account.setCurrentIndex(dialog.tax_account.findData(self.tax))
        dialog.add_line("Consulting", "2", "100.00", self.sales, taxable=True)
        dialog.add_line("Training", "1", "50.00", self.other, item_id="TRN-1")
        dialog.memo.setText("March work")

    def test_item_picker_lists_saved_inventory_items_and_refuses_an_unsaved_one(self):
        page = DocumentsPage(self.win)
        dialog = ItemizedDocumentDialog(self.ws, page, kind="AR")
        dialog.party.setCurrentIndex(dialog.party.findData(self.customer))
        dialog.date.setText("2026-03-01")
        dialog.add_line("Training", "1", "50.00", self.sales, item_id="TRN-1")
        picker = dialog.lines.cellWidget(0, 6)
        self.assertEqual(picker.currentData(), "TRN-1")
        self.assertEqual(picker.itemData(0), "")
        offered = [picker.itemData(i) for i in range(picker.count())]
        self.assertIn("TRN-1", offered)
        self.assertIn("TRN-1", picker.currentText())
        self.assertIn("Training materials", picker.currentText())
        # A legacy or removed item value is shown but cannot be approved as a stock link.
        picker.addItem("GONE (not a saved item)", "GONE")
        picker.setCurrentIndex(picker.findData("GONE"))
        self.assertIsNone(dialog.approve())
        self.assertIn("not a saved inventory item", dialog.notice.text())
        self.assertEqual(services.list_documents(self.ws), [])
        picker.setCurrentIndex(picker.findData("TRN-1"))
        self.assertEqual(dialog.approve(), "INV-0001")

    def test_new_invoice_dialog_previews_saves_draft_and_approves(self):
        page = DocumentsPage(self.win)
        self.assertEqual([b.text() for b in (page.itemized_invoice_button, page.itemized_bill_button,
                                             page.itemized_edit_button, page.itemized_preview_button,
                                             page.itemized_void_button)],
                         ["New itemized invoice...", "New itemized bill...", "Open / edit selected...",
                          "Preview / print selected...", "Void unposted selected..."])
        self.assertFalse(page.open_draft_button.isEnabled())
        self.assertFalse(page.discard_draft_button.isEnabled())
        dialog = ItemizedDocumentDialog(self.ws, page, kind="AR", on_draft_saved=page._refresh_drafts)
        self.assertIn("Totals not ready: Add at least one line", dialog.totals.text())
        self.fill_invoice(dialog)
        self.assertEqual(dialog.lines.rowCount(), 2)
        self.assertEqual(dialog.lines.item(0, 3).text(), "200.00")
        self.assertEqual(dialog.lines.item(1, 3).text(), "50.00")
        for wanted in ("Subtotal 250.00", "Discount 10.00", "Tax 15.84", "Total 255.84"):
            self.assertIn(wanted, dialog.totals.text())
        text = dialog.preview_text()
        for wanted in ("INVOICE INV-7001", "Synthetic Customer", "Due: 2026-03-31", "Consulting", "Training",
                       "Inventory item: TRN-1", "Net 30", "255.84", "DRAFT - not yet approved"):
            self.assertIn(wanted, text)

        draft_id = dialog.save_draft()
        self.assertTrue(draft_id.startswith("DRF-"))
        self.assertIn("Not in balances or the ledger", dialog.notice.text())
        self.assertEqual(dialog.result(), 0)
        self.assertEqual(services.list_documents(self.ws), [])
        self.assertEqual(page.draft_choice.count(), 1)
        self.assertIn("INV-7001", page.draft_choice.itemText(0))
        self.assertIn("255.84", page.draft_choice.itemText(0))
        self.assertTrue(page.open_draft_button.isEnabled())

        doc_id = dialog.approve()
        self.assertEqual(doc_id, "INV-7001")
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("approved for posting", dialog.notice.text())
        self.assertEqual(page.draft_choice.count(), 0)
        self.assertEqual([(r["id"], r["total"], r["balance"], r["ledger"])
                          for r in services.list_documents(self.ws)],
                         [("INV-7001", "255.84", "255.84", "pending native")])
        page.refresh()
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "INV-7001")
        self.assertEqual(page.table.item(0, 4).text(), "255.84")
        self.assertEqual(page.table.item(0, 5).text(), "255.84")
        self.assertEqual(page.table.item(0, 7).text(), "pending native")
        self.assertEqual(page.table.item(0, 8).text(), "2026-03-31")
        self.assertEqual(page.table.item(0, 9).text(), "Approved, pending native")

    def test_incomplete_or_invalid_fields_are_refused_and_keep_the_dialog_open(self):
        page = DocumentsPage(self.win)
        dialog = ItemizedDocumentDialog(self.ws, page, kind="AR")
        dialog.party.setCurrentIndex(dialog.party.findData(self.customer))
        dialog.date.setText("2026-03-01")
        dialog.add_line("", "1", "10.00", self.sales, taxable=True)
        self.assertIsNone(dialog.approve())
        self.assertIn("Not approved:", dialog.notice.text())
        self.assertIn("description is required", dialog.notice.text())
        dialog.lines.item(0, 0).setText("Service")
        dialog.tax_rate.setText("8.25")
        self.assertIsNone(dialog.approve())
        self.assertIn("Choose a tax account", dialog.notice.text())
        self.assertEqual(services.list_documents(self.ws), [])
        self.assertEqual(docs_drafts(self.store), [])
        self.assertEqual(dialog.result(), 0)
        dialog.tax_account.setCurrentIndex(dialog.tax_account.findData(self.tax))
        self.assertEqual(dialog.approve(), "INV-0001")
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_saved_draft_reopens_edits_discards_and_discards_from_page(self):
        page = DocumentsPage(self.win)
        first = ItemizedDocumentDialog(self.ws, page, kind="AR", on_draft_saved=page._refresh_drafts)
        self.fill_invoice(first, number="INV-7010")
        draft_id = first.save_draft()
        second = ItemizedDocumentDialog(self.ws, page, kind="AR", draft_id=draft_id,
                                        on_draft_saved=page._refresh_drafts)
        self.assertFalse(second.kind.isEnabled())
        self.assertEqual(second.lines.rowCount(), 2)
        self.assertEqual(second.party.currentData(), self.customer)
        self.assertEqual(second.document_number.text(), "INV-7010")
        self.assertEqual(second.tax_account.currentData(), self.tax)
        self.assertIn("Total 255.84", second.totals.text())
        second.lines.item(0, 0).setText("Advisory")
        second.lines.item(0, 2).setText("120.00")
        self.assertIn("Subtotal 290.00", second.totals.text())
        self.assertEqual(second.save_draft(), draft_id)
        self.assertEqual(documents.get_draft(self.store, draft_id)["lines"][0]["description"], "Advisory")
        page._refresh_drafts()
        page.draft_choice.setCurrentIndex(page.draft_choice.findData(draft_id))
        self.assertEqual(page.discard_selected_draft(), draft_id)
        self.assertIn("Draft discarded", page.itemized_notice.text())
        self.assertEqual(page.draft_choice.count(), 0)
        self.assertEqual(services.list_documents(self.ws), [])

    def test_edit_before_posting_then_read_only_after_posting(self):
        page = DocumentsPage(self.win)
        dialog = ItemizedDocumentDialog(self.ws, page, kind="AR")
        self.fill_invoice(dialog)
        doc_id = dialog.approve()
        page.refresh()
        page.table.selectRow(0)
        editor = ItemizedDocumentDialog(self.ws, page, kind="AR", doc_id=doc_id)
        self.assertFalse(editor.read_only)
        self.assertFalse(editor.kind.isEnabled())
        self.assertFalse(editor.document_number.isEnabled())
        self.assertTrue(editor.save_button.isHidden())
        self.assertEqual(editor.approve_button.text(), "Save changes")
        self.assertEqual(editor.post_button.text(), "Save and post to ledger")
        editor.lines.item(1, 2).setText("60.00")
        expected = documents.preview(editor.fields())["total"]
        self.assertNotEqual(expected, "255.84")
        self.assertIn(f"Total {expected}", editor.totals.text())
        self.assertEqual(editor.approve(), doc_id)
        self.assertEqual(documents.get_itemized(self.store, doc_id)["total"], expected)
        self.assertIn("saved", editor.notice.text())
        self.assertEqual(editor.notice.text(), "INV-7001 saved. Pending native until posted to the ledger.")
        page.refresh()
        page.table.selectRow(0)
        page.post_selected()
        self.assertIn("posted to the ledger as transaction", page.post_notice.text())
        page.refresh()
        self.assertEqual(page.table.item(0, 9).text(), "Posted")
        self.assertTrue(page.table.item(0, 7).text().startswith("posted native "))
        posted_editor = ItemizedDocumentDialog(self.ws, page, kind="AR", doc_id=doc_id)
        self.assertTrue(posted_editor.read_only)
        self.assertTrue(posted_editor.save_button.isHidden())
        self.assertTrue(posted_editor.approve_button.isHidden())
        self.assertTrue(posted_editor.post_button.isHidden())
        self.assertIn("posted to the ledger and cannot be edited", posted_editor.notice.text())
        self.assertFalse(posted_editor.lines.isEnabled())
        self.assertIsNone(posted_editor.approve())
        self.assertIn("posted to the ledger as transaction", posted_editor.preview_text())

    def test_preview_dialog_for_itemized_and_single_amount_documents(self):
        doc_id = documents.approve_document(self.store, {
            "kind": "AR", "party_id": self.customer, "posted_on": "2026-03-01",
            "document_number": "INV-7100",
            "lines": [{"description": "Consulting", "quantity": "2", "unit_price": "100.00",
                       "account_id": self.sales, "taxable": True}],
            "discount": "0", "tax_rate": "8.25", "tax_account": self.tax})
        services.post_document(self.ws, doc_id)
        preview = DocumentPreviewDialog(self.ws, None, doc_id=doc_id)
        text = preview.to_text()
        for wanted in ("INVOICE INV-7100", "Synthetic Customer", "Consulting", "Account: Sales", "Tax (8.25%",
                       "216.50", "Posted", "posted native"):
            self.assertIn(wanted, text)
        self.assertTrue(preview.print_button.isEnabled())
        self.assertEqual(preview.notice.text(), "")

        quick = services.create_document(self.ws, "AR", self.customer, "125.20", "2026-01-05")
        quick_preview = DocumentPreviewDialog(self.ws, None, doc_id=quick)
        self.assertIn(f"INVOICE {quick}", quick_preview.to_text())
        self.assertIn("125.20", quick_preview.to_text())
        self.assertIn("Pending native", quick_preview.to_text())

        missing = DocumentPreviewDialog(self.ws, None, doc_id="INV-9999")
        self.assertEqual(missing.to_text(), "")
        self.assertIn("Preview not available", missing.notice.text())
        self.assertFalse(missing.print_button.isEnabled())

    def test_bill_editor_approves_and_posts_then_refuses_without_engine(self):
        page = DocumentsPage(self.win)
        dialog = ItemizedDocumentDialog(self.ws, page, kind="AP")
        self.assertEqual([dialog.party.itemData(i) for i in range(dialog.party.count())], [self.vendor])
        dialog.party.setCurrentIndex(dialog.party.findData(self.vendor))
        dialog.date.setText("2026-04-02")
        dialog.add_line("Materials", "3", "20.00", self.materials)
        dialog.add_line("Office supplies", "1", "25.50", self.office, taxable=True)
        dialog.discount.setText("5.50")
        dialog.tax_rate.setText("5")
        dialog.tax_account.setCurrentIndex(dialog.tax_account.findData(self.tax))
        self.assertIn("Total 81.19", dialog.totals.text())
        doc_id = dialog.approve_and_post()
        self.assertEqual(doc_id, "BILL-0001")
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertIn("posted to the ledger as transaction", dialog.notice.text())
        page.refresh()
        self.assertEqual(page.table.item(0, 9).text(), "Posted")
        self.assertTrue(page.table.item(0, 7).text().startswith("posted native "))

        # With no native engine configured, the approved document is kept pending and the message says so.
        offline_ws = services.open_company(self.path, None)
        offline = ItemizedDocumentDialog(offline_ws, None, kind="AP")
        offline.party.setCurrentIndex(offline.party.findData(self.vendor))
        offline.date.setText("2026-04-03")
        offline.add_line("Postage", "1", "9.00", self.materials)
        offline_id = offline.approve_and_post()
        self.assertEqual(offline_id, "BILL-0002")
        self.assertIn("Approved as BILL-0002, but not posted:", offline.notice.text())
        self.assertIn("pending native", offline.notice.text())
        rows = {r["id"]: r for r in services.list_documents(offline_ws)}
        self.assertEqual(rows["BILL-0002"]["ledger"], "pending native")

    def test_void_unposted_from_page_and_refuse_posted_or_blank_reason(self):
        page = DocumentsPage(self.win)
        doc_id = documents.approve_document(self.store, {
            "kind": "AR", "party_id": self.customer, "posted_on": "2026-03-01", "document_number": "INV-7200",
            "lines": [{"description": "Consulting", "quantity": "1", "unit_price": "100.00",
                       "account_id": self.sales, "taxable": False}],
            "discount": "0", "tax_rate": "0", "tax_account": ""})
        page.refresh()
        page.table.selectRow(0)
        self.assertIsNone(page.do_void(doc_id, " "))
        self.assertIn("Not voided:", page.itemized_notice.text())
        self.assertIn("Reason is required", page.itemized_notice.text())
        record = page.do_void(doc_id, "Wrong customer")
        self.assertEqual(record["id"], doc_id)
        self.assertIn("voided", page.itemized_notice.text())
        self.assertEqual(page.table.rowCount(), 0)
        self.assertEqual([r["id"] for r in documents.voided_rows(self.store)], [doc_id])

        posted_id = documents.approve_document(self.store, {
            "kind": "AR", "party_id": self.customer, "posted_on": "2026-03-01", "document_number": "INV-7201",
            "lines": [{"description": "Consulting", "quantity": "1", "unit_price": "100.00",
                       "account_id": self.sales, "taxable": False}],
            "discount": "0", "tax_rate": "0", "tax_account": ""})
        services.post_document(self.ws, posted_id)
        page.refresh()
        page.table.selectRow(0)
        self.assertIsNone(page.do_void(posted_id, "Try to void"))
        self.assertIn("Not voided:", page.itemized_notice.text())
        self.assertIn("posted to the ledger", page.itemized_notice.text())
        self.assertEqual(len(services.list_documents(self.ws)), 1)

    def test_selected_quick_document_is_not_opened_in_the_itemized_editor(self):
        page = DocumentsPage(self.win)
        quick = services.create_document(self.ws, "AR", self.customer, "50.00", "2026-03-01")
        page.refresh()
        page.table.selectRow(0)
        self.assertIsNone(page.open_selected_itemized())
        self.assertIn(f"{quick} is not itemized", page.itemized_notice.text())

    def test_document_editor_fields_are_exposed_for_roles_and_errors(self):
        # No signed-in desktop user: services.require allows work. A signed-in read-only role is covered
        # by the shared role tests; here a posted document is the read-only case.
        page = DocumentsPage(self.win)
        dialog = ItemizedDocumentDialog(self.ws, page, kind="AR")
        self.fill_invoice(dialog)
        self.assertEqual(dialog.fields()["tax_account"], self.tax)
        self.assertEqual(len(dialog.fields()["lines"]), 2)
        dialog.lines.selectRow(1)
        dialog.remove_line()
        self.assertEqual(dialog.lines.rowCount(), 1)
        self.assertIn("Subtotal 200.00", dialog.totals.text())
        dialog.kind.setCurrentIndex(dialog.kind.findData("AP"))
        self.assertEqual(dialog.kind_code, "AP")
        # The party list follows the kind and line account lists switch to expense accounts.
        self.assertEqual([dialog.party.itemData(i) for i in range(dialog.party.count())], [self.vendor])
        combo = dialog.lines.cellWidget(0, 4)
        options = {combo.itemData(i) for i in range(combo.count())}
        self.assertIn(self.materials, options)
        self.assertNotIn(self.sales, options)


def docs_drafts(store):
    return documents.list_drafts(store)


if __name__ == "__main__":
    unittest.main()
