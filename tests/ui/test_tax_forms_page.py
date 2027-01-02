import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from aera import security
from aera.ui import sample_company, services, tax_forms_service as svc
from aera.ui.shell import MainWindow
from aera.ui.tax_forms_page import TaxFormsPage
from tests.test_chart_accounts_controlled import ControlledLedgerEngine

APP = QApplication.instance() or QApplication([])


class TaxFormsScreenTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(security.sign_out_all)
        self.folder = Path(folder.name)
        self.window = MainWindow(self.folder / "config", engine=ControlledLedgerEngine())
        self.addCleanup(self.window.close)
        self.window.workspace = sample_company.create(self.folder / "T.aera", ControlledLedgerEngine())
        self.page = TaxFormsPage(self.window)

    def choose(self, form):
        self.page.form.setCurrentIndex(self.page.form.findData(form))

    def test_every_form_previews_and_saves_from_the_test_company(self):
        for form in svc.FORMS:
            if form in ("txwages", "dewages", "mswages", "deuiwages", "945"):  # covered in test_opening_payroll.py, test_mswages.py, test_deuiwages.py
                continue
            self.choose(form)
            if form == "941":
                self.page.quarter.setCurrentIndex(3)
            self.page.preview()
            self.assertGreater(self.page.lines.rowCount(), 0, f"{form}: {self.page.notice.text()}")
            target = self.folder / f"{form}.pdf"
            self.assertTrue(self.page.save_to(target), f"{form}: {self.page.notice.text()}")
            self.assertTrue(target.read_bytes().startswith(b"%PDF"))

    def test_only_the_texas_wage_file_can_be_made_for_2027(self):
        from unittest import mock
        from aera import txus
        self.page.year.setCurrentText("2027")
        self.choose("941")
        self.assertIsNone(self.page.preview())
        self.assertIn("Only the 2026 version", self.page.notice.text())
        self.choose("txwages")
        with mock.patch.object(txus, "wage_file", return_value=b"0\r\n1\r\n2\r\n3\r\n") as made:
            self.assertIsNotNone(self.page.preview(), self.page.notice.text())
        self.assertEqual(made.call_args.args[-1], 2027)

    def test_details_are_edited_and_saved_in_the_company_file(self):
        self.page.select_subject("employer", "")
        self.page.set_detail("name", "Renamed Test Co")
        self.page.save_details()
        self.assertEqual(svc.profile(self.window.workspace)["employer"]["name"], "Renamed Test Co")

    def test_missing_details_are_named_and_no_file_is_written(self):
        svc.save_details(self.window.workspace, "employer", "", {"name": "No EIN"})
        self.choose("941")
        self.page.quarter.setCurrentIndex(3)
        target = self.folder / "no.pdf"
        self.assertFalse(self.page.save_to(target))
        self.assertIn("ein", self.page.notice.text())
        self.assertFalse(target.exists())

    def test_the_user_role_cannot_see_or_change_tax_details(self):
        security.sign_in(self.window.workspace.path, {"username": "clerk", "role": "user"})
        with self.assertRaises(security.AccessDenied):
            svc.profile(self.window.workspace)
        self.page.refresh()
        self.assertEqual(self.page.details.rowCount(), 0)

    def test_the_screen_is_in_the_navigation(self):
        self.window.open_page("taxforms")
        self.assertIn("taxforms", self.window.pages)
