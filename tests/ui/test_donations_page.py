import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.ui.donations_page import DonationsPage, STATUS
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])


def donor_fields(name="Synthetic Donor", **overrides):
    fields = {"name": name, "address": "1 Test Way", "email": "donor@example.test", "phone": "555-0100"}
    fields.update(overrides)
    return fields


def gift_fields(donor_id, **overrides):
    fields = {"donor_id": donor_id, "date": "2026-03-04", "amount": "125.00", "fund": "General",
              "restriction": "unrestricted", "method": "check", "note": ""}
    fields.update(overrides)
    return fields


class DonationsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config = Path(self.folder.name) / "config"
        self.win = MainWindow(self.config)
        self.addCleanup(self.win.close)

    def test_page_explains_what_is_saved_and_handles_no_company(self):
        page = DonationsPage(self.win)
        self.assertEqual(page.status.text(), STATUS)
        self.assertIn("No company is open", page.notice.text())
        self.assertEqual(page.donor_table.rowCount(), 0)
        self.assertEqual(page.gift_table.rowCount(), 0)
        for label in ("New donor...", "New gift...", "Print receipt...", "Print year-end statement..."):
            self.assertIn(label, page.buttons)

    def test_create_donor_and_gift_tables_fund_totals_and_persistence(self):
        self.win.load_demo_company()
        page = DonationsPage(self.win)
        self.assertTrue(page.status.text().startswith("[DEMO] "))
        donor = page.do_save_donor(donor_fields())
        self.assertIsNotNone(donor)
        self.assertEqual(page.donor_table.rowCount(), 1)
        self.assertEqual(page.donor_table.item(0, 0).text(), "Synthetic Donor")
        self.assertEqual(page.donor_table.item(0, 1).text(), "donor@example.test")
        self.assertEqual(page.donor_table.item(0, 3).text(), "0.00")

        gift = page.do_create_gift(gift_fields(donor["donor_id"]))
        self.assertIsNotNone(gift)
        self.assertEqual(gift["receipt_number"], "R-2026-0001")
        self.assertEqual(page.gift_table.rowCount(), 1)
        self.assertEqual(page.gift_table.item(0, 0).text(), "R-2026-0001")
        self.assertEqual(page.gift_table.item(0, 2).text(), "Synthetic Donor")
        self.assertEqual(page.gift_table.item(0, 5).text(), "check")
        self.assertEqual(page.gift_table.item(0, 6).text(), "125.00")
        self.assertEqual(page.donor_table.item(0, 3).text(), "125.00")
        self.assertIn("General: total 125.00", page.fund_totals.text())
        self.assertIn("unrestricted 125.00", page.fund_totals.text())

        second = page.do_create_gift(gift_fields(donor["donor_id"], amount="50.00", fund="Building",
                                                 restriction="temporarily restricted", date="2026-04-01"))
        self.assertEqual(second["receipt_number"], "R-2026-0002")
        self.assertEqual(page.donor_table.item(0, 3).text(), "175.00")
        self.assertIn("Building: total 50.00 (unrestricted 0.00, temporarily restricted 50.00", page.fund_totals.text())

        reopened = MainWindow(self.config)
        self.addCleanup(reopened.close)
        reopened.load_demo_company()
        again = DonationsPage(reopened)
        self.assertEqual(again.donor_table.rowCount(), 1)
        self.assertEqual(again.gift_table.rowCount(), 2)
        self.assertEqual(again.gift_table.item(1, 0).text(), "R-2026-0002")

    def test_print_receipt_and_statement_write_pdf_files(self):
        self.win.load_demo_company()
        page = DonationsPage(self.win)
        donor = page.do_save_donor(donor_fields())
        gift = page.do_create_gift(gift_fields(donor["donor_id"]))
        receipt_path = Path(self.folder.name) / "receipt.pdf"
        self.assertEqual(page.do_receipt_pdf(gift["gift_id"], receipt_path), receipt_path)
        self.assertTrue(receipt_path.read_bytes().startswith(b"%PDF"))
        self.assertIn("Receipt PDF saved", page.notice.text())

        page.do_create_gift(gift_fields(donor["donor_id"], amount="25.00", date="2026-05-01"))
        statement_path = Path(self.folder.name) / "statement.pdf"
        self.assertEqual(page.do_statement_pdf(donor["donor_id"], 2026, statement_path), statement_path)
        self.assertTrue(statement_path.read_bytes().startswith(b"%PDF"))
        self.assertIn("Giving statement PDF saved", page.notice.text())

        self.assertIsNone(page.do_receipt_pdf("missing", receipt_path))
        self.assertIn("Receipt not saved", page.notice.text())
        self.assertIsNone(page.do_statement_pdf(donor["donor_id"], "26", statement_path))
        self.assertIn("Year must be four digits", page.notice.text())
        self.assertIsNone(page.do_statement_pdf("missing", 2026, statement_path))
        self.assertIn("Statement not saved", page.notice.text())

    def test_refusals_are_shown_and_nothing_is_saved(self):
        self.win.load_demo_company()
        page = DonationsPage(self.win)
        self.assertIsNone(page.do_save_donor(donor_fields(name="")))
        self.assertIn("Donor not saved", page.notice.text())
        self.assertEqual(page.donor_table.rowCount(), 0)
        donor = page.do_save_donor(donor_fields())
        self.assertIsNone(page.do_create_gift(gift_fields(donor["donor_id"], amount="0")))
        self.assertIn("Gift not saved", page.notice.text())
        self.assertIsNone(page.do_create_gift(gift_fields("missing")))
        self.assertIn("Gift not saved", page.notice.text())
        self.assertEqual(page.gift_table.rowCount(), 0)
        self.assertEqual(page.fund_totals.text(), "No gifts yet.")

    def test_dialogs_return_values(self):
        from aera.ui.donations_page import DonorDialog, GiftDialog
        donor_dialog = DonorDialog(None)
        donor_dialog.fields["name"].setText("Typed Donor")
        self.assertEqual(donor_dialog.values()["name"], "Typed Donor")
        gift_dialog = GiftDialog([{"donor_id": "d1", "name": "Typed Donor"}])
        gift_dialog.amount.setText("10.00")
        gift_dialog.fund.setText("General")
        values = gift_dialog.values()
        self.assertEqual(values["donor_id"], "d1")
        self.assertEqual(values["amount"], "10.00")
        self.assertEqual(values["restriction"], "unrestricted")
        self.assertEqual(values["method"], "cash")


if __name__ == "__main__":
    unittest.main()
