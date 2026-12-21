"""Tests for the official W-4, 1096, 944 and W-2c fills added for M17. Synthetic only.

The official PDFs are not committed. Set AERA_IRS_FORM_DIR (or populate /tmp/irs) with the
official files to run the fill tests; without the cache the tests skip rather than download.
"""
import os
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import (form_matrix, irs_form_944, irs_form_1096, irs_form_w2c, irs_form_w4, irs_forms,
                  tax_forms)
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeResult, PayRun
from aera.storage import CompanyStore

CACHE = Path(os.environ.get("AERA_IRS_FORM_DIR", "/tmp/irs"))
HAVE_FORMS = all((CACHE / name).is_file() for name in ("fw4.pdf", "f1096.pdf", "f944.pdf", "fw2c.pdf"))
INFO = {"employer_name": "Synthetic Employer LLC",
        "employer_address": "1 Main St, Testville TX 70000", "employer_ein": "12-3456789"}


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    store = CompanyStore(path)
    tax_forms.save_form_info(store, INFO)
    return store


def result(employee_id="E-1", gross="2000.00", pretax="0.00", fica_wages="2000.00",
           income_tax="120.50", ss="124.00", medicare="29.00", additional="0.00"):
    return EmployeeResult(employee_id=employee_id, name=f"Synthetic {employee_id}", state="TX",
                          gross=D(gross), pretax=D(pretax), posttax=D("0.00"),
                          fica_wages=D(fica_wages), income_tax=D(income_tax),
                          state_income_tax=D("0.00"), ss_employee=D(ss),
                          medicare_employee=D(medicare), additional_medicare=D(additional),
                          ss_employer=D(ss), medicare_employer=D(medicare),
                          futa_employer=D("0.00"), net_pay=D("0.00"))


def save_run(store, run_id, day, results):
    save_pay_run(store, PayRun(run_id, day, day.year, "Preparer A", "approved", "Approver B",
                               tuple(results)))


class NewFormsTableTests(unittest.TestCase):
    def test_forms_are_registered(self):
        for key in ("w4", "1096", "944", "w2c"):
            self.assertIn(key, irs_forms.FORMS)
            self.assertTrue(irs_forms.form_url(key).startswith("https://www.irs.gov/pub/irs-pdf/"))
        self.assertEqual(form_matrix.get("W-4").status, "supported_partial")
        self.assertTrue(form_matrix.get("W-4").official_fill)
        self.assertEqual(form_matrix.get("1096").status, "supported_partial")
        self.assertEqual(form_matrix.get("944").status, "supported_partial")
        self.assertEqual(form_matrix.get("W-2c").status, "supported_partial")


@unittest.skipUnless(HAVE_FORMS, "Official IRS PDF cache not present; fill tests skipped.")
class OfficialFillTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for key in ("w4", "1096", "944", "w2c"):
            irs_forms.check_form(key, folder=CACHE)

    def test_w4_fields_and_official_fill(self):
        mapping, warnings = irs_form_w4.fields_w4(
            first_name_middle_initial="Pat A", last_name="Doe", address="1 Main St",
            city_state_zip="Testville, TX 70000", ssn="000-00-0000", filing_status="single",
            multiple_jobs=True, step3a_credit="100", step3b_credit="50",
            step4a_other_income="200", step4c_extra_withholding="20")
        self.assertEqual(mapping[irs_form_w4.FIELD_MAP["step3_total"]], "150")
        self.assertEqual(mapping[irs_form_w4.FIELD_MAP["filing_single"]], "/1")
        self.assertEqual(mapping[irs_form_w4.FIELD_MAP["multiple_jobs"]], "/1")
        self.assertTrue(any("not saved" in w for w in warnings))
        out = irs_form_w4.fill_w4_pdf(
            self.folder / "w4.pdf", folder=CACHE, first_name_middle_initial="Pat A",
            last_name="Doe", address="1 Main St", city_state_zip="Testville, TX 70000",
            ssn="000-00-0000", filing_status="head_of_household", exempt=True)
        self.assertTrue(out.is_file())
        from pypdf import PdfReader
        fields = PdfReader(str(out)).get_fields() or {}
        self.assertEqual(fields[irs_form_w4.FIELD_MAP["last_name"]].get("/V"), "Doe")
        self.assertEqual(fields[irs_form_w4.FIELD_MAP["filing_head_of_household"]].get("/V"), "/3")
        self.assertEqual(fields[irs_form_w4.FIELD_MAP["exempt"]].get("/V"), "/1")
        with self.assertRaises(irs_form_w4.IrsFormW4Error):
            irs_form_w4.fields_w4(first_name_middle_initial="Pat", last_name="Doe",
                                  ssn="000", step3a_credit="10.50")
        with self.assertRaises(irs_form_w4.IrsFormW4Error):
            irs_form_w4.fields_w4(first_name_middle_initial="Pat", last_name="Doe", ssn="000",
                                  exempt=True, step4c_extra_withholding="10")

    def test_1096_fields_and_official_fill(self):
        mapping, warnings = irs_form_1096.fields_1096(
            filer_name="Synthetic LLC", street_address="1 Main St", city="Testville", state="TX",
            zip="70000", ein="12-3456789", total_forms=2, federal_tax_withheld="10.50",
            total_amount="1200.00", form_type="1099-nec", title="Owner")
        self.assertEqual(mapping[irs_form_1096.FIELD_MAP["box3_total_forms"]], "2")
        self.assertEqual(mapping[irs_form_1096.FIELD_MAP["box4_tax_withheld"]], "10.50")
        self.assertIn("not calculated", " ".join(warnings))
        out = irs_form_1096.fill_1096_pdf(
            self.folder / "1096.pdf", folder=CACHE, filer_name="Synthetic LLC",
            street_address="1 Main St", city="Testville", state="TX", zip="70000",
            ein="12-3456789", total_forms=2, federal_tax_withheld="10.50",
            total_amount="1200.00", form_type="1099-misc", title="Owner")
        from pypdf import PdfReader
        fields = PdfReader(str(out)).get_fields() or {}
        self.assertEqual(fields[irs_form_1096.FIELD_MAP["filer_name"]].get("/V"), "Synthetic LLC")
        self.assertEqual(fields[irs_form_1096.FIELD_MAP["box5_total_amount"]].get("/V"), "1200.00")
        misc = "topmostSubform[0].Page1[0].F1099-MISC[0].c1_1[0]"
        self.assertEqual(fields[misc].get("/V"), "/22")
        with self.assertRaises(irs_form_1096.IrsForm1096Error):
            irs_form_1096.fields_1096(filer_name="Synthetic LLC", total_forms=0,
                                      form_type="1099-nec")
        with self.assertRaises(irs_form_1096.IrsForm1096Error):
            irs_form_1096.fields_1096(filer_name="Synthetic LLC", ssn="000", total_forms=1,
                                      form_type="unknown")

    def test_944_fields_under_2500_and_official_fill(self):
        store = new_store(self.folder)
        save_run(store, "RUN-1", date(2026, 1, 15), [
            result(gross="2100.00", pretax="100.00", fica_wages="2000.00", income_tax="120.50",
                   ss="124.00", medicare="29.00", additional="1.00"),
            result("E-2", gross="1000.00", fica_wages="1000.00", income_tax="50.00",
                   ss="62.00", medicare="14.50")])
        save_run(store, "RUN-2", date(2026, 2, 15), [
            result(gross="1050.00", pretax="50.00", fica_wages="1000.00", income_tax="30.00",
                   ss="62.00", medicare="14.50")])
        mapping, warnings = irs_form_944.fields_944(store, 2026, deposits="100.00")
        fm = irs_form_944.FIELD_MAP
        self.assertEqual((mapping[fm["line1_dollars"]], mapping[fm["line1_cents"]]), ("4000", "00"))
        self.assertEqual((mapping[fm["line2_dollars"]], mapping[fm["line2_cents"]]), ("200", "50"))
        self.assertEqual((mapping[fm["line4a_col2_dollars"]], mapping[fm["line4a_col2_cents"]]),
                         ("496", "00"))
        self.assertEqual((mapping[fm["line4c_col2_dollars"]], mapping[fm["line4c_col2_cents"]]),
                         ("116", "00"))
        self.assertEqual((mapping[fm["line4e_dollars"]], mapping[fm["line4e_cents"]]), ("613", "00"))
        self.assertEqual((mapping[fm["line9_dollars"]], mapping[fm["line9_cents"]]), ("813", "50"))
        self.assertEqual((mapping[fm["line11_dollars"]], mapping[fm["line11_cents"]]), ("713", "50"))
        self.assertEqual(mapping[fm["schedule_under_2500"]], "/1")
        self.assertIsNone(mapping.get(fm["schedule_monthly"]))
        self.assertIn("4b", " ".join(warnings))
        out = irs_form_944.fill_944_pdf(store, 2026, self.folder / "944.pdf", folder=CACHE,
                                        deposits="100.00", signer={"printed_name": "Pat Doe",
                                        "title": "Owner", "phone": "555-0100"})
        from pypdf import PdfReader
        fields = PdfReader(str(out)).get_fields() or {}
        self.assertEqual(fields[fm["name"]].get("/V"), "Synthetic Employer LLC")
        self.assertEqual(fields[fm["line9_dollars"]].get("/V"), "813")
        self.assertEqual(fields[fm["signer_printed_name"]].get("/V"), "Pat Doe")
        with self.assertRaises(irs_form_944.IrsForm944Error):
            irs_form_944.fields_944(store, 2025)
        with self.assertRaises(irs_form_944.IrsForm944Error):
            irs_form_944.fields_944(store, 2026, deposits="100.00", overpayment_choice="refund")

    def test_944_monthly_schedule_for_large_liability(self):
        store = new_store(self.folder)
        save_run(store, "BIG", date(2026, 3, 15), [
            result(gross="30000.00", fica_wages="30000.00", income_tax="3000.00",
                   ss="1860.00", medicare="435.00")])
        mapping, warnings = irs_form_944.fields_944(store, 2026, deposits="8000.00",
                                                   overpayment_choice="refund",
                                                   routing_number="000000000",
                                                   account_number="12345",
                                                   account_type="checking")
        fm = irs_form_944.FIELD_MAP
        self.assertEqual((mapping[fm["line9_dollars"]], mapping[fm["line9_cents"]]), ("7590", "00"))
        self.assertEqual(mapping[fm["schedule_monthly"]], "/1")
        self.assertIsNone(mapping.get(fm["schedule_under_2500"]))
        # March is line 13c: ThirdQuarter? No, March is FirstQuarter f2_5/f2_6.
        self.assertEqual(mapping["topmostSubform[0].Page2[0].FirstQuarter[0].f2_5[0]"], "7590")
        self.assertEqual(mapping["topmostSubform[0].Page2[0].FirstQuarter[0].f2_6[0]"], "00")
        self.assertEqual((mapping[fm["line12a_dollars"]], mapping[fm["line12a_cents"]]), ("410", "00"))
        self.assertEqual(mapping[fm["line12b_send_refund"]], "/1")
        self.assertEqual(mapping[fm["line12d_checking"]], "/1")
        self.assertIn("Part 2 monthly liabilities", " ".join(warnings))

    def test_w2c_fields_and_official_fill(self):
        kwargs = dict(employer_name_address="Synthetic LLC\n1 Main St\nTestville TX 70000",
                      employer_ein="12-3456789", tax_year="2026",
                      employee_correct_ssn="000-00-0000", corrected_ssn_name=True,
                      previously_reported_ssn="111-11-1111",
                      employee_first_name="Pat", employee_last_name="Doe",
                      employee_address="1 Main St Testville TX 70000",
                      boxes={"1": {"previous": "1000.00", "correct": "1100.00"},
                             "2": {"previous": "100.00", "correct": "110.00"}})
        mapping, warnings = irs_form_w2c.fields_w2c(**kwargs)
        for label, fields in irs_form_w2c._COPY_FIELDS.items():
            self.assertEqual(mapping[fields["employer_ein"]], "12-3456789", label)
            self.assertEqual(mapping[fields["box1_correct"]], "1100.00", label)
            self.assertEqual(mapping[fields["corrected_ssn_name"]], "/1", label)
        self.assertIn("Copy A is left blank", " ".join(warnings))
        out = irs_form_w2c.fill_w2c_pdf(self.folder / "w2c.pdf", folder=CACHE, **kwargs)
        from pypdf import PdfReader
        fields = PdfReader(str(out)).get_fields() or {}
        copy_b = irs_form_w2c._COPY_FIELDS["B"]
        self.assertEqual(fields[copy_b["box2_correct"]].get("/V"), "110.00")
        copy_a = "topmostSubform[0].CopyA[0].Box1_Correct_ReadOrder[0].f1_12[0]"
        self.assertNotEqual(fields.get(copy_a, {}).get("/V"), "1100.00")
        with self.assertRaises(irs_form_w2c.IrsFormW2cError):
            irs_form_w2c.fields_w2c(employer_name_address="X", employer_ein="bad",
                                    tax_year="2026", boxes={"1": {"correct": "1.00"}})
        with self.assertRaises(irs_form_w2c.IrsFormW2cError):
            irs_form_w2c.fields_w2c(employer_name_address="X", employer_ein="12-3456789",
                                    tax_year="26", boxes={"1": {"correct": "1.00"}})
        with self.assertRaises(irs_form_w2c.IrsFormW2cError):
            irs_form_w2c.fields_w2c(employer_name_address="X", employer_ein="12-3456789",
                                    tax_year="2026", boxes={"15": {"correct": "1.00"}})


if __name__ == "__main__":
    unittest.main()
