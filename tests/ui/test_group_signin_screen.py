"""The group screen asks for a protected company's sign-in and uses it for that load only. Synthetic data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import security
from aera.storage import CompanyStore
from aera.ui import entry_service, services, worksheets
from aera.ui.shell import MainWindow
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class GroupSignInScreenTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(security.sign_out_all)
        root = Path(folder.name)
        engine = ControlledLedgerEngine()
        self.window = MainWindow(root / "config", engine=engine)
        self.addCleanup(self.window.close)
        self.window.workspace = services.create_company(root / "Parent.aera", "Parent", engine)
        staffed = services.create_company(root / "Staffed.aera", "Staffed", engine)
        security.create_user(CompanyStore(staffed.path), "viewer", "synthetic-viewer-pass", role="user")
        ids = {name: identity for identity, name, _kind in entry_service.accounts(staffed)}
        sales = next(i for i, _n, k in entry_service.accounts(staffed) if k == "INCOME")
        entry_service.post_command(staffed, entry_service.new_register_command(
            staffed, ids["Operating bank"], sales, "2026-05-01", "Sale", D("100.00"), None))

    def test_the_sign_in_is_asked_for_and_not_kept(self):
        page = worksheets.PAGES["group"](self.window)
        asked = []

        def answer(title, label, secret):
            asked.append((title, label, secret))
            return "viewer" if not secret else "synthetic-viewer-pass"

        page.load_from_books("Staffed", ask=answer)
        self.assertEqual(asked, [("Staffed", "Username in Staffed", False), ("Staffed", "Password for viewer", True)])
        rows = [[page.grids["balances"].item(r, c).text() for c in range(3)]
                for r in range(page.grids["balances"].rowCount())]
        self.assertEqual(sorted(r[2] for r in rows), ["-100.00", "100.00"])
        page.load_from_books("Staffed", ask=lambda *a: None)  # cancelled: nothing was remembered
        self.assertIn("sign in as one of them", page.notice.text())


if __name__ == "__main__":
    unittest.main()
