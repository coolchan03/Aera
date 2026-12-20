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

from aera import vendor_tax_store
from aera.company import CompanyService
from aera.party_book import create_document, record_payment, save_party
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeInput, StateRules, W4Inputs, run_payroll
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DemoEngine
from aera.ui.shell import MainWindow
from aera.ui.tax_forms_page import TaxFormsPage

APP = QApplication.instance() or QApplication([])
W4 = W4Inputs(step2_box=False, step3=D("0"), step4a=D("0"), step4b=D("0"), step4c=D("0"))
VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "9 Vendor Way", "email": "",
          "phone": "", "default_terms": ""}
SETUP = {"employer_name": "Synthetic Employer LLC", "employer_address": "1 Main St, Testville TX 70000",
         "employer_ein": "12-3456789", "state_id": "TX-12345", "contact_name": "Pat Doe",
         "contact_phone": "555-0100", "contact_email": "pat@example.invalid"}
IRDS = Path("/tmp/irs")
IRDS2026 = Path("/tmp/irs2026")
HAVE_FORMS = all((IRDS / name).is_file() for name in
                 ("f941.pdf", "f940.pdf", "fw2.pdf", "fw3.pdf", "f1099nec.pdf", "f1099msc.pdf",
                  "fw9.pdf")) and (IRDS2026 / "fw2.pdf").is_file() and (IRDS2026 / "fw3.pdf").is_file()


def emp(employee_id="E-1", state="TX", salary="2000.00"):
    return EmployeeInput(employee_id=employee_id, name=f"Synthetic {employee_id}", state=state,
                         filing_status="single", pay_periods=26, regular_hours=None,
                         overtime_hours=D("0"), hourly_rate=None, salary=D(salary),
                         overtime_threshold=D("40"), overtime_multiplier=D("1.5"), w4=W4, pretax=(),
                         posttax=(), prior_ss=D("0"), prior_medicare=D("0"), prior_futa=D("0"))


@unittest.skipUnless(HAVE_FORMS, "official IRS PDFs not present in /tmp/irs and /tmp/irs2026")
class OfficialFormsPageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        cache = self.folder / "cache"
        cache.mkdir()
        for name in ("f941.pdf", "f940.pdf", "fw2.pdf", "fw3.pdf", "f1099nec.pdf", "f1099msc.pdf",
                     "fw9.pdf"):
            shutil.copy(IRDS / name, cache / name)
        shutil.copy(IRDS2026 / "fw2.pdf", cache / "fw2-2026.pdf")
        shutil.copy(IRDS2026 / "fw3.pdf", cache / "fw3-2026.pdf")
        patcher = mock.patch.dict(os.environ, {"AERA_IRS_FORM_DIR": str(cache)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.win = MainWindow(self.folder / "config")
        self.addCleanup(self.win.close)
        self.path = self.folder / "official-forms.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Official Forms")
        store = CompanyStore(self.path)
        save_pay_run(store, run_payroll("RUN-1", date(2026, 2, 15),
                                        [emp("E-1", "TX"), emp("E-2", "FL", "1000.00")],
                                        "Preparer A", 2026, StateRules()))
        vend = save_party(store, VENDOR)["id"]
        vendor_tax_store.set_eligibility(store, vend, True, "independent contractor")
        bill = create_document(store, "AP", vend, "500.00", "2026-01-05")
        record_payment(store, bill, "300.00", "2026-03-10")

    def _open(self):
        workspace = services.open_company(self.path, None)
        self.win._open(workspace)
        page = TaxFormsPage(self.win)
        page.year.setText("2026")
        page.refresh()
        page.do_save_setup(dict(SETUP))
        return page

    def test_form941_and_940(self):
        page = self._open()
        page.q941_signer_name.setText("Pat Doe")
        page.q941_signer_title.setText("Owner")
        page.q941_signer_phone.setText("555-0100")
        target = self.folder / "form-941.pdf"
        self.assertEqual(page.do_form941_pdf(target, 1), target)
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form 941 (Q1)", page.notice.text())
        form940 = self.folder / "form-940.pdf"
        self.assertEqual(page.do_form940_pdf(form940), form940)
        self.assertTrue(form940.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form 940", page.notice.text())
        self.assertIn("- ", page.notice.text())

    def test_w2_w3_1099_nec_misc_w9(self):
        page = self._open()
        page.w2_ssn.setText("123-45-6789")
        page.w2_address.setText("10 Worker Rd, Testville TX 70000")
        page.w2_table.setCurrentCell(0, 0)
        w2 = self.folder / "form-w2.pdf"
        self.assertEqual(page.do_w2_official(w2), w2)
        self.assertTrue(w2.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form W-2", page.notice.text())
        w3 = self.folder / "form-w3.pdf"
        self.assertEqual(page.do_w3_official(w3), w3)
        self.assertIn("Saved filled Form W-3", page.notice.text())

        page._on_pick_nec(0, 0)
        page.nec_tin.setText("98-7654321")
        page.nec_table.setCurrentCell(0, 0)
        nec = self.folder / "form-1099-nec.pdf"
        self.assertEqual(page.do_nec_official(nec), nec)
        self.assertTrue(nec.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form 1099-NEC", page.notice.text())

        misc = self.folder / "form-1099-misc.pdf"
        page.misc_name.setText("Synthetic Recipient")
        page.misc_tin.setText("11-1111111")
        self.assertIsNone(page.do_misc_official(misc))
        self.assertIn("not saved", page.notice.text())
        page.misc_boxes["1"].setText("250.00")
        self.assertEqual(page.do_misc_official(misc), misc)
        self.assertTrue(misc.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form 1099-MISC", page.notice.text())

        page.w9_name1.setText("Synthetic Vendor")
        page.w9_classification.setCurrentIndex(1)
        page.w9_ein.setText("98-7654321")
        w9 = self.folder / "form-w9.pdf"
        self.assertEqual(page.do_w9_pdf(w9), w9)
        self.assertTrue(w9.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved filled Form W-9", page.notice.text())

    def test_no_company_and_bad_quarter(self):
        page = TaxFormsPage(self.win)
        for call in (page.do_form941_pdf, page.do_form940_pdf):
            self.assertIsNone(call(self.folder / "none.pdf"))
            self.assertIn("No company is open", page.notice.text())
        page = self._open()
        self.assertIsNone(page.do_form941_pdf(self.folder / "bad.pdf", 9))
        self.assertIn("Form 941 not saved", page.notice.text())
        self.assertFalse((self.folder / "bad.pdf").exists())
