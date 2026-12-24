"""Group balances from company files with their own password or users, given credentials for that call only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import security
from aera.storage import CompanyStore
from aera.ui import book_links, entry_service, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class GroupSignInTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(security.sign_out_all)
        root = Path(folder.name)
        engine = ControlledLedgerEngine()
        self.ws = services.create_company(root / "Parent.aera", "Parent", engine)
        self.users = services.create_company(root / "Staffed.aera", "Staffed", engine)
        security.create_user(CompanyStore(self.users.path), "owner", "synthetic-owner-pass", role="admin")
        security.create_user(CompanyStore(self.users.path), "viewer", "synthetic-viewer-pass", role="user")
        self.locked = services.create_company(root / "Locked.aera", "Locked", engine,
                                              password="synthetic-company-pass")
        for ws in (self.users, self.locked):
            ids = {name: identity for identity, name, _kind in entry_service.accounts(ws)}
            sales = next(i for i, _n, k in entry_service.accounts(ws) if k == "INCOME")
            entry_service.post_command(ws, entry_service.new_register_command(
                ws, ids["Operating bank"], sales, "2026-05-01", "Sale", D("100.00"), None))

    def test_protected_companies_need_their_own_credentials(self):
        with self.assertRaisesRegex(ValueError, "sign in as one of them"):
            book_links.company_balances(self.ws, ["Staffed"])
        with self.assertRaisesRegex(ValueError, "own password"):
            book_links.company_balances(self.ws, ["Locked"])
        with self.assertRaisesRegex(ValueError, "sign-in for Staffed is not right"):
            book_links.company_balances(self.ws, ["Staffed"], {"Staffed": {"username": "owner",
                                                                           "user_password": "wrong-password"}})
        rows = book_links.company_balances(
            self.ws, ["Staffed", "Locked"],
            {"Staffed": {"username": "viewer", "user_password": "synthetic-viewer-pass"},
             "Locked": {"password": "synthetic-company-pass"}})
        # Each company: bank +100 and sales -100.
        for company in ("Staffed", "Locked"):
            mine = [row for row in rows if row[0] == company]
            self.assertEqual(sorted(row[2] for row in mine), [D("-100.00"), D("100.00")])

    def test_the_web_screen_takes_the_file_name_with_or_without_its_ending(self):
        from aera.web_screens import SCREENS
        screen = SCREENS["group"]
        result = screen.run(self.ws, "load", {"load": "Locked.aera", "signin_company": "Locked.aera",
                                              "company_password": "synthetic-company-pass"}, {}, "admin")
        self.assertIn("Loaded from your books", result["message"])

    def test_a_wrong_company_password_is_refused(self):
        from aera import encryption
        encryption.forget_key(self.locked.path)
        with self.assertRaisesRegex(ValueError, "password for Locked is not right"):
            book_links.company_balances(self.ws, ["Locked"], {"Locked": {"password": "not-the-password"}})


if __name__ == "__main__":
    unittest.main()
