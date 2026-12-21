"""UI tests for the W-4, 1096, 944 and W-2c tabs on the Tax forms screen."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shutil
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication

from aera import tax_forms
from aera.company import CompanyService
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeResult, PayRun
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow
from aera.ui.tax_forms_page import TaxFormsPage

APP = QApplication.instance() or QApplication([])
IRDS = Path("/tmp/irs")
HAVE_FORMS = all((IRDS / name).is_file() for name in ("fw4.pdf", "f1096.pdf", "f944.pdf", "fw2c.pdf"))
SETUP = {"employer_name": "Synthetic Employer LLC",
         "employer_address": "1 Main St, Testville TX 70000", "employer_ein": "12-3456789"}


@unittest.skipUnless(HAVE_FORMS, "official IRS PDFs not present in /tmp/irs")
class AdditionalFormsPageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        cache = self.folder / "cache"
        cache.mkdir()
        for name in ("fw4.pdf", "f1096.pdf", "f944.pdf", "fw2c.pdf"):
            shutil.copy(IRDS / name, cache / name)
        patcher = mock.patch.dict(os.environ, {"AERA_IRS_FORM_DIR": str(cache)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.win = MainWindow(self.folder / "config")
        self.addCleanup(self.win.close)
        self.path = self.folder / "additional.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Additional Forms")
        store = CompanyStore(self.path)
        tax_forms.save_form_info(store, SETUP)
        result = EmployeeResult(employee_id="E-1", name="Synthetic E-1", state="TX",
                                gross=D("2000.00"), pretax=D("0.00"), posttax=D("0.00"),
                                fica_wages=D("2000.00"), income_tax=D("120.50"),
                                state_income_tax=D("0.00"), ss_employee=D("124.00"),
                                medicare_employee=D("29.00"), additional_medicare=D("0.00"),
                                ss_employer=D("124.00"), medicare_employer=D("29.00"),
                                futa_employer=D("0.00"), net_pay=D("0.00"))
        save_pay_run(store, PayRun("RUN-1", date(2026, 1, 15), 2026, "Preparer A", "approved",
                                   "Approver B", (result,)))
        workspace = services.open_company(self.path, None)
        self.win._open(workspace)
        self.page = TaxFormsPage(self.win)
        self.page.year.setText("2026")

    def test_w4_1096_944_w2c_tabs_fill_pdfs(self):
        page = self.page
        page.w4_first.setText("Pat A")
        page.w4_last.setText("Doe")
        page.w4_ssn.setText("000-00-0000")
        page.w4_filing.setCurrentIndex(1)
        w4 = self.folder / "w4.pdf"
        self.assertEqual(page.do_w4_pdf(w4), w4)
        self.assertTrue(w4.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form W-4", page.notice.text())

        page.f1096_filer.setText("Synthetic LLC")
        page.f1096_ein.setText("12-3456789")
        page.f1096_forms.setText("1")
        page.f1096_amount.setText("500.00")
        f1096 = self.folder / "1096.pdf"
        self.assertEqual(page.do_1096_pdf(f1096), f1096)
        self.assertTrue(f1096.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form 1096", page.notice.text())

        page.f944_deposits.setText("100.00")
        page.f944_signer_name.setText("Pat Doe")
        f944 = self.folder / "944.pdf"
        self.assertEqual(page.do_form944_pdf(f944), f944)
        self.assertTrue(f944.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form 944", page.notice.text())

        page.w2c_employer.setText("Synthetic LLC, 1 Main St, Testville TX 70000")
        page.w2c_ein.setText("12-3456789")
        page.w2c_year.setText("2026")
        page.w2c_first.setText("Pat")
        page.w2c_last.setText("Doe")
        row = page.w2c_box_rows["1"]
        page.w2c_boxes.item(row, 1).setText("1000.00")
        page.w2c_boxes.item(row, 2).setText("1100.00")
        w2c = self.folder / "w2c.pdf"
        self.assertEqual(page.do_w2c_pdf(w2c), w2c)
        self.assertTrue(w2c.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form W-2c", page.notice.text())

    def test_bad_values_refused_without_files(self):
        page = self.page
        page.w4_first.setText("")
        self.assertIsNone(page.do_w4_pdf(self.folder / "bad-w4.pdf"))
        self.assertIn("Form W-4 not saved", page.notice.text())
        page.f1096_filer.setText("Synthetic LLC")
        page.f1096_forms.setText("zero")
        self.assertIsNone(page.do_1096_pdf(self.folder / "bad-1096.pdf"))
        self.assertIn("whole number", page.notice.text())
        page.w2c_employer.setText("Synthetic LLC")
        page.w2c_ein.setText("bad")
        self.assertIsNone(page.do_w2c_pdf(self.folder / "bad-w2c.pdf"))
        self.assertIn("Form W-2c not saved", page.notice.text())
        self.assertFalse((self.folder / "bad-w4.pdf").exists())
        self.assertFalse((self.folder / "bad-1096.pdf").exists())
        self.assertFalse((self.folder / "bad-w2c.pdf").exists())


if __name__ == "__main__":
    unittest.main()
