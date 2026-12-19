import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera.company import CompanyService
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.donations_page import DonationsPage, GiftAccountsDialog, GiftDialog
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME


def donor_fields(name="Synthetic Donor", **overrides):
    fields = {"name": name, "address": "1 Test Way", "email": "donor@example.test", "phone": "555-0100"}
    fields.update(overrides)
    return fields


def gift_fields(donor_id, **overrides):
    fields = {"donor_id": donor_id, "date": "2026-03-04", "amount": "125.00", "fund": "General",
              "restriction": "unrestricted", "method": "check", "note": "",
              "deposit_account_id": BANK, "revenue_account_id": INCOME}
    fields.update(overrides)
    return fields


class NonprofitPostingPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def _page(self):
        self.win.load_demo_company()
        return DonationsPage(self.win)

    def test_buttons_and_posted_column_exist(self):
        page = self._page()
        self.assertIn("Post gift to ledger", page.buttons)
        self.assertIn("Set posting accounts...", page.buttons)
        self.assertEqual(page.gift_table.horizontalHeaderItem(7).text(), "Posted")
        page_widgets = DonationsPage(self.win)  # fresh page with no rows
        self.assertEqual(page_widgets.gift_table.rowCount(), 0)

    def test_post_gift_posts_journal_and_marks_row(self):
        page = self._page()
        store = CompanyStore(self.win.workspace.path)
        before = len(read_postings(store))
        donor = page.do_save_donor(donor_fields())
        gift = page.do_create_gift(gift_fields(donor["donor_id"]))
        self.assertEqual(page.gift_table.item(0, 7).text(), "")
        result = page.do_post_gift(gift["gift_id"])
        self.assertIsNotNone(result)
        self.assertTrue(result["posted"])
        self.assertEqual(result["amount"], D("125.00"))
        self.assertIn("Gift R-2026-0001 posted (journal ", page.notice.text())
        self.assertEqual(page.gift_table.item(0, 7).text(), "Posted")
        postings = read_postings(store)
        self.assertEqual(len(postings), before + 1)
        self.assertEqual(postings[-1]["splits"], [[BANK, "125.00"], [INCOME, "-125.00"]])
        again = page.do_post_gift(gift["gift_id"])
        self.assertTrue(again["already_posted"])
        self.assertIn("was already posted", page.notice.text())
        self.assertEqual(len(read_postings(store)), before + 1)

    def test_missing_accounts_refusal_and_set_accounts_then_post(self):
        page = self._page()
        store = CompanyStore(self.win.workspace.path)
        before = len(read_postings(store))
        donor = page.do_save_donor(donor_fields())
        gift = page.do_create_gift(gift_fields(donor["donor_id"], deposit_account_id="", revenue_account_id=""))
        self.assertIsNone(page.do_post_gift(gift["gift_id"]))
        self.assertIn("deposit account", page.notice.text())
        self.assertIn("Nothing was posted", page.notice.text())
        self.assertEqual(len(read_postings(store)), before)
        self.assertEqual(page.gift_table.item(0, 7).text(), "")
        saved = page.do_set_gift_accounts(gift["gift_id"], BANK, INCOME)
        self.assertIsNotNone(saved)
        self.assertIn("Posting accounts saved", page.notice.text())
        result = page.do_post_gift(gift["gift_id"])
        self.assertTrue(result["posted"])
        self.assertEqual(page.gift_table.item(0, 7).text(), "Posted")
        self.assertEqual(len(read_postings(store)), before + 1)
        self.assertIsNone(page.do_set_gift_accounts(gift["gift_id"], INCOME, BANK))
        self.assertIn("already posted", page.notice.text())

    def test_no_engine_and_no_company_show_messages(self):
        path = Path(self.folder.name) / "no_engine.aera"
        CompanyService(DemoEngine()).create(path, name="No engine synthetic")
        self.win._open(services.Workspace(path, "No engine synthetic", False, None))
        page = DonationsPage(self.win)
        donor = page.do_save_donor(donor_fields())
        gift = page.do_create_gift(gift_fields(donor["donor_id"]))
        result = page.do_post_gift(gift["gift_id"])
        self.assertIsNone(result)
        self.assertIn("No ledger engine is available. Nothing was posted.", page.notice.text())
        self.assertEqual(read_postings(CompanyStore(path)), [])
        self.assertEqual(page.gift_table.item(0, 7).text(), "")

    def test_no_company_and_missing_selection(self):
        page = DonationsPage(self.win)
        self.assertIsNone(page.do_post_gift("missing"))
        self.assertIn("No company is open. Nothing was posted.", page.notice.text())
        page._on_post_gift()
        self.assertIn("No company is open. Nothing was posted.", page.notice.text())
        self._page()
        page = DonationsPage(self.win)
        page._on_post_gift()
        self.assertIn("Select a gift first", page.notice.text())
        page._on_set_accounts()
        self.assertIn("Select a gift first", page.notice.text())

    def test_dialogs_carry_posting_accounts(self):
        accounts = [(BANK, "Synthetic bank", "ASSET"), (INCOME, "Synthetic income", "INCOME")]
        dialog = GiftDialog([{"donor_id": "d1", "name": "Typed Donor"}], accounts=accounts)
        dialog.amount.setText("10.00")
        self.assertEqual(dialog.values()["deposit_account_id"], "")
        dialog.deposit_account.setCurrentIndex(dialog.deposit_account.findData(INCOME))
        dialog.revenue_account.setCurrentIndex(dialog.revenue_account.findData(BANK))
        values = dialog.values()
        self.assertEqual((values["deposit_account_id"], values["revenue_account_id"]), (INCOME, BANK))
        # a dialog with no account list still works
        plain = GiftDialog([{"donor_id": "d1", "name": "Typed Donor"}])
        self.assertEqual(plain.deposit_account.count(), 1)
        accounts_dialog = GiftAccountsDialog(accounts, {"deposit_account_id": INCOME,
                                                         "revenue_account_id": ""})
        self.assertEqual(accounts_dialog.values(), {"deposit_account_id": INCOME, "revenue_account_id": ""})
        accounts_dialog.revenue_account.setCurrentIndex(accounts_dialog.revenue_account.findData(BANK))
        self.assertEqual(accounts_dialog.values()["revenue_account_id"], BANK)


if __name__ == "__main__":
    unittest.main()
