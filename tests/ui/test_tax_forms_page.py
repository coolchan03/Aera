import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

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


def emp(employee_id="E-1", state="TX", salary="2000.00"):
    return EmployeeInput(employee_id=employee_id, name=f"Synthetic {employee_id}", state=state,
                         filing_status="single", pay_periods=26, regular_hours=None, overtime_hours=D("0"),
                         hourly_rate=None, salary=D(salary), overtime_threshold=D("40"),
                         overtime_multiplier=D("1.5"), w4=W4, pretax=(), posttax=(), prior_ss=D("0"),
                         prior_medicare=D("0"), prior_futa=D("0"))


class TaxFormsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)
        self.path = Path(self.folder.name) / "tax-forms.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Tax Forms")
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
        return TaxFormsPage(self.win)

    def test_no_company_messages(self):
        page = TaxFormsPage(self.win)
        self.assertIn("No company is open", page.notice.text())
        target = Path(self.folder.name) / "none.pdf"
        self.assertIsNone(page.do_save_setup(SETUP))
        self.assertIsNone(page.do_w2_pdf(target))
        self.assertIsNone(page.do_w3_pdf(target))
        self.assertIsNone(page.do_nec_pdf(target))
        self.assertIsNone(page.do_misc_pdf(target))
        self.assertFalse(target.exists())

    def test_setup_save_and_refusal(self):
        page = self._open()
        page.year.setText("2026")
        page.refresh()
        for key, edit in page.setup_edits.items():
            edit.setText(SETUP[key])
        saved = page.do_save_setup()
        self.assertIsNotNone(saved)
        self.assertEqual(saved["employer_ein"], "12-3456789")
        self.assertIn("Form setup saved", page.notice.text())
        page.setup_edits["employer_ein"].setText("bad")
        self.assertIsNone(page.do_save_setup())
        self.assertIn("Setup not saved", page.notice.text())
        # The saved setup was not overwritten by the refused save.
        self.assertEqual(page.setup_edits["employer_name"].text(), "Synthetic Employer LLC")
        reloaded = self._open()
        self.assertEqual(reloaded.setup_edits["employer_ein"].text(), "12-3456789")

    def test_w2_w3_tables_and_pdf(self):
        page = self._open()
        page.year.setText("2026")
        page.refresh()
        self.assertEqual(page.w2_table.rowCount(), 2)
        self.assertEqual(page.w2_table.item(0, 0).text(), "E-1")
        self.assertEqual(page.w2_table.item(0, 2).text(), "TX")
        self.assertEqual(page.w2_table.item(1, 2).text(), "FL")
        self.assertIn("Forms W-2 for 2026: 2", page.w3_label.text())
        target = Path(self.folder.name) / "w2.pdf"
        # No setup saved yet: refused with a clear message.
        self.assertIsNone(page.do_w2_pdf(target, "E-1"))
        self.assertIn("Save the form setup", page.notice.text())
        page.do_save_setup(dict(SETUP))
        page.w2_ssn.setText("123-45-6789")
        page.w2_table.setCurrentCell(0, 0)
        result = page.do_w2_pdf(target)
        self.assertEqual(result, target)
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertIn("Draft only", page.notice.text())
        w3 = Path(self.folder.name) / "w3.pdf"
        self.assertEqual(page.do_w3_pdf(w3), w3)
        self.assertTrue(w3.read_bytes().startswith(b"%PDF"))
        self.assertIn("Saved W-3 draft PDF for 2 form(s)", page.notice.text())
        page.year.setText("nope")
        page.refresh()
        self.assertIn("Year must be", page.notice.text())
        self.assertEqual(page.w2_table.rowCount(), 0)

    def test_nec_and_misc_pdfs(self):
        page = self._open()
        page.year.setText("2026")
        page.refresh()
        page.do_save_setup(dict(SETUP))
        self.assertEqual(page.nec_table.rowCount(), 1)
        self.assertEqual(page.nec_table.item(0, 0).text(), "Synthetic Vendor")
        self.assertEqual(page.nec_table.item(0, 1).text(), "300.00")
        page._on_pick_nec(0, 0)
        self.assertEqual(page.nec_name.text(), "Synthetic Vendor")
        page.nec_tin.setText("98-7654321")
        page.nec_table.setCurrentCell(0, 0)
        nec = Path(self.folder.name) / "nec.pdf"
        self.assertEqual(page.do_nec_pdf(nec), nec)
        self.assertTrue(nec.read_bytes().startswith(b"%PDF"))
        self.assertIn("Draft only", page.notice.text())
        # No vendor selected is refused.
        self.assertIsNone(page.do_nec_pdf(Path(self.folder.name) / "none.pdf", "missing"))
        self.assertIn("Select a vendor", page.notice.text())

        misc = Path(self.folder.name) / "misc.pdf"
        page.misc_boxes["1"].setText("250.00")
        self.assertIsNone(page.do_misc_pdf(misc))
        self.assertIn("not saved", page.notice.text())
        self.assertIn("Recipient name", page.notice.text())
        page.misc_name.setText("Synthetic Recipient")
        page.misc_tin.setText("11-1111111")
        self.assertEqual(page.do_misc_pdf(misc), misc)
        self.assertTrue(misc.read_bytes().startswith(b"%PDF"))
        self.assertIn("Draft only", page.notice.text())
        page.misc_boxes["1"].setText("abc")
        self.assertIsNone(page.do_misc_pdf(Path(self.folder.name) / "bad.pdf"))
        self.assertIn("not saved", page.notice.text())
