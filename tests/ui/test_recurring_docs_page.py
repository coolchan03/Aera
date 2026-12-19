import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import party_book
from aera.storage import CompanyStore
from aera.ui.recurring_docs_page import RecurringDocsPage, TemplateDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def fields(customer_id, **overrides):
    base = {"name": "Monthly retainer", "customer_id": customer_id, "frequency": "monthly",
            "next_date": "2026-01-31", "terms": "Net 30",
            "lines": [{"description": "Synthetic service", "amount": "100.00"}]}
    base.update(overrides)
    return base


class RecurringDocsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        store = CompanyStore(self.win.workspace.path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic Customer"})
        return RecurringDocsPage(self.win), customer

    def test_no_company_message(self):
        page = RecurringDocsPage(self.win)
        self.assertIn("No company is open", page.notice.text())

    def test_create_pause_and_resume(self):
        page, customer = self._page()
        record = page.do_create(fields(customer["id"]))
        self.assertIsNotNone(record)
        self.assertEqual(record["number"], "RINV-0001")
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "RINV-0001")
        self.assertEqual(page.table.item(0, 1).text(), "Monthly retainer")
        self.assertEqual(page.table.item(0, 2).text(), "Synthetic Customer")
        self.assertEqual(page.table.item(0, 3).text(), "Monthly")
        self.assertEqual(page.table.item(0, 4).text(), "2026-01-31")
        self.assertEqual(page.table.item(0, 5).text(), "Active")
        self.assertEqual(page.table.item(0, 6).text(), "100.00")
        paused = page.do_set_paused(record["template_id"], True)
        self.assertTrue(paused["paused"])
        self.assertEqual(page.table.item(0, 5).text(), "Paused")
        self.assertIn("paused", page.notice.text())
        page.do_set_paused(record["template_id"], False)
        self.assertEqual(page.table.item(0, 5).text(), "Active")

    def test_create_now_updates_row_and_invoice(self):
        page, customer = self._page()
        record = page.do_create(fields(customer["id"]))
        invoice_id = page.do_create_now(record["template_id"])
        self.assertTrue(invoice_id.startswith("INV-"))
        self.assertEqual(page.table.item(0, 4).text(), "2026-02-28")
        self.assertEqual(page.table.item(0, 7).text(), invoice_id)
        self.assertIn("not posted", page.notice.text())
        docs = party_book.list_documents(CompanyStore(self.win.workspace.path), "AR")
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["id"], invoice_id)
        self.assertEqual(docs[0]["total"], "100.00")
        # manual date still works while paused
        page.do_set_paused(record["template_id"], True)
        second = page.do_create_now(record["template_id"], "2026-03-05")
        self.assertNotEqual(second, invoice_id)
        self.assertEqual(page.table.item(0, 7).text(), second)

    def test_update_remove_and_refusals(self):
        page, customer = self._page()
        first = page.do_create(fields(customer["id"]))
        second = page.do_create(fields(customer["id"], name="Second", frequency="weekly",
                                       next_date="2026-02-01"))
        updated = page.do_update(first["template_id"],
                                 fields(customer["id"], name="Renamed", frequency="quarterly",
                                        lines=[{"description": "Changed", "amount": "25.00"}]))
        self.assertEqual((updated["name"], updated["total"], updated["frequency"]),
                         ("Renamed", "25.00", "quarterly"))
        self.assertIsNotNone(page.do_select(first["template_id"]))
        self.assertTrue(page.do_remove(second["template_id"]))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertFalse(page.do_remove("missing"))
        self.assertIsNone(page.do_create(fields(customer["id"], lines=[])))
        self.assertIn("line", page.notice.text().lower())
        self.assertIsNone(page.do_create_now("missing"))
        self.assertIsNone(page.do_create_now(first["template_id"], "not-a-date"))
        self.assertIsNone(page.do_set_paused("missing", True))
        self.assertEqual(page.table.rowCount(), 1)

    def test_dialog_values_and_edit(self):
        record = {"template_id": "t1", "number": "RINV-0001", "name": "Saved", "customer_id": "c1",
                  "lines": [{"description": "One", "amount": "10.00"}], "total": "10.00", "terms": "Net 30",
                  "frequency": "yearly", "next_date": "2026-04-01", "paused": False,
                  "last_created_on": "", "last_invoice_id": ""}
        dialog = TemplateDialog([{"id": "c1", "name": "Synthetic Customer"}], record)
        self.assertEqual(dialog.name.text(), "Saved")
        self.assertEqual(dialog.frequency.currentData(), "yearly")
        self.assertEqual(dialog.next_date.text(), "2026-04-01")
        dialog.add_line("Two", "5.00")
        values = dialog.values()
        self.assertEqual(values["customer_id"], "c1")
        self.assertEqual(values["lines"], [{"description": "One", "amount": "10.00"},
                                           {"description": "Two", "amount": "5.00"}])
        self.assertEqual(dialog.total_label.text(), "Total: 15.00")


if __name__ == "__main__":
    unittest.main()
