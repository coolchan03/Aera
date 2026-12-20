"""Tests for the official 2026 Form 941 field mapping and fill."""
import logging
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import irs_form_941, irs_forms, tax_forms
from aera.irs_form_941 import FIELD_MAP, Form941Error
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeResult, PayRun
from aera.storage import CompanyStore

INFO = {"employer_name": "Synthetic Employer LLC",
        "employer_address": "1 Main St, Testville TX 70000",
        "employer_ein": "12-3456789", "state_id": "TX-12345", "contact_name": "Pat Doe",
        "contact_phone": "555-0100", "contact_email": "pat@example.invalid"}


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    return CompanyStore(path)


def result(employee_id="E-1", gross="2000.00", pretax="0.00", fica_wages="2000.00",
           income_tax="120.50", ss="124.00", medicare="29.00", additional="0.00",
           ss_employer=None, medicare_employer=None):
    ss_employer = ss if ss_employer is None else ss_employer
    medicare_employer = medicare if medicare_employer is None else medicare_employer
    return EmployeeResult(employee_id=employee_id, name=f"Synthetic {employee_id}", state="TX",
                          gross=D(gross), pretax=D(pretax), posttax=D("0.00"),
                          fica_wages=D(fica_wages), income_tax=D(income_tax),
                          state_income_tax=D("0.00"), ss_employee=D(ss),
                          medicare_employee=D(medicare), additional_medicare=D(additional),
                          ss_employer=D(ss_employer), medicare_employer=D(medicare_employer),
                          futa_employer=D("0.00"), net_pay=D("0.00"))


def save_run(store, run_id, day, results):
    save_pay_run(store, PayRun(run_id, day, day.year, "Preparer A", "approved", "Approver B",
                               tuple(results)))


def value(mapping, name):
    return mapping.get(FIELD_MAP[name])


class Form941FieldTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        tax_forms.save_form_info(self.store, INFO)
        save_run(self.store, "RUN-1", date(2026, 1, 15),
                 [result(gross="2100.00", pretax="100.00", fica_wages="2000.00", income_tax="120.50",
                         ss="124.00", medicare="29.00", additional="1.00"),
                  result("E-2", gross="1000.00", fica_wages="1000.00", income_tax="50.00",
                         ss="62.00", medicare="14.50")])
        save_run(self.store, "RUN-2", date(2026, 2, 15),
                 [result(gross="1050.00", pretax="50.00", fica_wages="1000.00",
                         income_tax="30.00", ss="62.00", medicare="14.50")])
        save_run(self.store, "RUN-Q3", date(2026, 8, 15), [result(gross="9999.00")])
        save_run(self.store, "RUN-OLD", date(2025, 2, 15), [result(gross="7777.00")])

    def test_field_map_names_exist_in_map(self):
        self.assertEqual(len(FIELD_MAP), len(set(FIELD_MAP.values())))
        for name in ("line2_dollars", "line5e_cents", "month3_cents", "voucher_quarter_4"):
            self.assertIn(name, FIELD_MAP)

    def test_quarter_figures_and_header(self):
        mapping, warnings = irs_form_941.fields_941(self.store, 2026, 1)
        expected = {
            "ein_first": "12", "ein_second": "3456789", "name": "Synthetic Employer LLC",
            "address": "1 Main St", "city": "Testville", "state": "TX", "zip": "70000",
            "quarter_1": "/1", "page2_name": "Synthetic Employer LLC",
            "page2_ein_first": "12", "page2_ein_second": "3456789",
            "line1": "2",
            "line2_dollars": "4000", "line2_cents": "00",
            "line3_dollars": "200", "line3_cents": "50",
            "line5a_col1_dollars": "4000", "line5a_col1_cents": "00",
            "line5a_col2_dollars": "496", "line5a_col2_cents": "00",
            "line5c_col1_dollars": "4000", "line5c_col1_cents": "00",
            "line5c_col2_dollars": "116", "line5c_col2_cents": "00",
            "line5d_col2_dollars": "1", "line5d_col2_cents": "00",
            "line5e_dollars": "613", "line5e_cents": "00",
            "line6_dollars": "813", "line6_cents": "50",
            "line10_dollars": "813", "line10_cents": "50",
            "line12_dollars": "813", "line12_cents": "50",
        }
        for name, expected_value in expected.items():
            self.assertEqual(value(mapping, name), expected_value, name)
        for name in ("quarter_2", "quarter_3", "quarter_4", "line5b_col1_dollars",
                     "line5b_col2_dollars", "line5f_dollars", "line7_dollars", "line8_dollars",
                     "line9_dollars", "line11_dollars", "line13_dollars", "line14_dollars",
                     "line15a_dollars", "line15b_apply_to_next", "line15b_send_refund",
                     "routing_number", "account_number", "schedule_monthly", "month1_dollars",
                     "print_name", "voucher_amount_dollars"):
            self.assertIsNone(value(mapping, name), name)
        joined = " ".join(warnings)
        self.assertIsNone(value(mapping, "line5d_col1_dollars"))
        self.assertIsNone(value(mapping, "line5d_col1_cents"))
        self.assertIn("Line 1", joined)
        self.assertIn("5b", joined)
        self.assertIn("Line 5d column 1", joined)
        self.assertIn("Line 13", joined)
        self.assertIn("Part 2 line 16", joined)
        self.assertIn("handwritten", joined)
        self.assertNotIn("does not equal", joined)

    def test_deposits_and_balance_or_overpayment(self):
        mapping, _ = irs_form_941.fields_941(self.store, "2026", "Q1", deposits="800.00")
        self.assertEqual(value(mapping, "line13_dollars"), "800")
        self.assertEqual(value(mapping, "line14_dollars"), "13")
        self.assertEqual(value(mapping, "line14_cents"), "50")
        self.assertIsNone(value(mapping, "line15a_dollars"))
        mapping, _ = irs_form_941.fields_941(self.store, 2026, 1, deposits=D("900"))
        self.assertIsNone(value(mapping, "line14_dollars"))
        self.assertEqual(value(mapping, "line15a_dollars"), "86")
        self.assertEqual(value(mapping, "line15a_cents"), "50")
        mapping, _ = irs_form_941.fields_941(self.store, 2026, 1, deposits="813.50")
        self.assertIsNone(value(mapping, "line15a_dollars"))
        self.assertEqual(value(mapping, "line14_dollars"), "0")
        self.assertEqual(value(mapping, "line14_cents"), "00")

    def test_monthly_schedule_part2(self):
        mapping, warnings = irs_form_941.fields_941(self.store, 2026, 1, schedule="monthly")
        self.assertEqual(value(mapping, "schedule_monthly"), "/2")
        self.assertIsNone(value(mapping, "schedule_semiweekly"))
        self.assertEqual(value(mapping, "month1_dollars"), "630")
        self.assertEqual(value(mapping, "month1_cents"), "50")
        self.assertEqual(value(mapping, "month2_dollars"), "183")
        self.assertEqual(value(mapping, "month2_cents"), "00")
        self.assertEqual(value(mapping, "month3_dollars"), "0")
        self.assertEqual(value(mapping, "month3_cents"), "00")
        self.assertEqual(value(mapping, "part2_total_dollars"), "813")
        self.assertEqual(value(mapping, "part2_total_cents"), "50")
        self.assertNotIn("does not equal line 12", " ".join(warnings))
        mapping, _ = irs_form_941.fields_941(self.store, 2026, 1, schedule="under_2500")
        self.assertEqual(value(mapping, "schedule_under_2500"), "/1")
        self.assertIsNone(value(mapping, "month1_dollars"))
        mapping, _ = irs_form_941.fields_941(self.store, 2026, 1, schedule="semiweekly")
        self.assertEqual(value(mapping, "schedule_semiweekly"), "/3")

    def test_signer_and_voucher(self):
        mapping, warnings = irs_form_941.fields_941(
            self.store, 2026, 1,
            signer={"typed_name": "Pat Doe", "title": "Owner", "phone": "555-0100",
                    "sign_date": "2026-04-30"},
            payment="813.50")
        self.assertEqual(value(mapping, "print_name"), "Pat Doe")
        self.assertEqual(value(mapping, "print_title"), "Owner")
        self.assertEqual(value(mapping, "print_phone"), "555-0100")
        self.assertIn("handwritten", " ".join(warnings))
        self.assertEqual(value(mapping, "voucher_ein_first"), "12")
        self.assertEqual(value(mapping, "voucher_ein_second"), "3456789")
        self.assertEqual(value(mapping, "voucher_amount_dollars"), "813")
        self.assertEqual(value(mapping, "voucher_amount_cents"), "50")
        self.assertEqual(value(mapping, "voucher_quarter_1"), "/1")
        self.assertEqual(value(mapping, "voucher_name"), "Synthetic Employer LLC")
        self.assertEqual(value(mapping, "voucher_address"), "1 Main St")
        self.assertEqual(value(mapping, "voucher_city_state_zip"), "Testville, TX 70000")

    def test_untracked_additional_medicare_warns(self):
        store = new_store(tempfile.mkdtemp(dir=self.folder.name))
        tax_forms.save_form_info(store, INFO)
        save_run(store, "RUN-4", date(2026, 11, 15),
                 [result(gross="5000.00", fica_wages="5000.00", income_tax="900.00",
                         ss="310.00", medicare="72.50", additional="45.00")])
        mapping, warnings = irs_form_941.fields_941(store, 2026, 4)
        self.assertEqual(value(mapping, "quarter_4"), "/4")
        self.assertEqual(value(mapping, "line5d_col2_dollars"), "45")
        self.assertIsNone(value(mapping, "line5d_col1_dollars"))
        self.assertIn("Line 5d column 1", " ".join(warnings))
        self.assertEqual(value(mapping, "line5d_col2_cents"), "00")
        self.assertEqual(value(mapping, "line5e_dollars"), "810")
        self.assertEqual(value(mapping, "line5e_cents"), "00")

    def test_address_that_does_not_split_warns(self):
        store = new_store(tempfile.mkdtemp(dir=self.folder.name))
        tax_forms.save_form_info(store, dict(INFO, employer_address="1 Main Street"))
        mapping, warnings = irs_form_941.fields_941(store, 2026, 1)
        self.assertEqual(value(mapping, "address"), "1 Main Street")
        self.assertIsNone(value(mapping, "city"))
        self.assertIn("City, State and ZIP", " ".join(warnings))

    def test_empty_quarter_is_zero_not_missing(self):
        mapping, warnings = irs_form_941.fields_941(self.store, 2026, 2)
        self.assertEqual(value(mapping, "line1"), "0")
        self.assertEqual(value(mapping, "line2_dollars"), "0")
        self.assertEqual(value(mapping, "line2_cents"), "00")
        self.assertEqual(value(mapping, "line12_dollars"), "0")
        self.assertEqual(value(mapping, "line12_cents"), "00")
        self.assertNotIn("Line 1 shows", " ".join(warnings))

    def test_refusals(self):
        for args in ((2025, 1), (2027, 1), ("2026x", 1)):
            with self.assertRaises(Form941Error):
                irs_form_941.fields_941(self.store, *args)
        for quarter in (0, 5, "Q5", True, "first"):
            with self.assertRaises(Form941Error):
                irs_form_941.fields_941(self.store, 2026, quarter)
        for bad in (-1, "abc", True, "NaN"):
            with self.assertRaises(Form941Error):
                irs_form_941.fields_941(self.store, 2026, 1, deposits=bad)
        with self.assertRaises(Form941Error):
            irs_form_941.fields_941(self.store, 2026, 1, schedule="weekly")
        with self.assertRaises(Form941Error):
            irs_form_941.fields_941(self.store, 2026, 1, signer={"nope": "x"})
        with self.assertRaises(Form941Error):
            irs_form_941.fields_941(self.store, 2026, 1, signer={"name": "A", "typed_name": "A"})
        with self.assertRaises(Form941Error):
            irs_form_941.fields_941(self.store, 2026, 1, payment=0)
        with self.assertRaises(Form941Error):
            irs_form_941.fields_941(self.store, 2026, 1, payment="-5")

    def test_missing_setup_refused(self):
        store = new_store(tempfile.mkdtemp(dir=self.folder.name))
        with self.assertRaises(Form941Error):
            irs_form_941.fields_941(store, 2026, 1)


class Form941PdfTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        tax_forms.save_form_info(self.store, INFO)
        save_run(self.store, "RUN-1", date(2026, 1, 15),
                 [result(gross="2100.00", pretax="100.00", fica_wages="2000.00",
                         income_tax="120.50", ss="124.00", medicare="29.00", additional="1.00"),
                  result("E-2", gross="1000.00", fica_wages="1000.00", income_tax="50.00",
                         ss="62.00", medicare="14.50")])
        save_run(self.store, "RUN-2", date(2026, 2, 15),
                 [result(gross="1050.00", pretax="50.00", fica_wages="1000.00",
                         income_tax="30.00", ss="62.00", medicare="14.50")])

    def _form_folder(self):
        local = Path("/tmp/irs")
        if (local / "f941.pdf").is_file():
            return local
        try:
            irs_forms.check_form("941", folder=self.folder.name)
        except irs_forms.IrsFormError:
            self.skipTest("official Form 941 PDF is not available offline")
        return Path(self.folder.name)

    def test_fill_official_pdf_values_and_appearances(self):
        from pypdf import PdfReader
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        folder = self._form_folder()
        output = Path(self.folder.name) / "out" / "941-q1.pdf"
        wrote = irs_form_941.fill_941_pdf(
            self.store, 2026, 1, output, folder=folder, deposits="800.00",
            schedule="monthly", signer={"name": "Pat Doe", "title": "Owner"},
            payment="13.50")
        self.assertEqual(wrote, output)
        reader = PdfReader(str(output))
        fields = reader.get_fields()
        self.assertEqual(fields[FIELD_MAP["line1"]].get("/V"), "2")
        self.assertEqual(fields[FIELD_MAP["line2_dollars"]].get("/V"), "4000")
        self.assertEqual(fields[FIELD_MAP["line2_cents"]].get("/V"), "00")
        self.assertEqual(fields[FIELD_MAP["line12_dollars"]].get("/V"), "813")
        self.assertEqual(fields[FIELD_MAP["line12_cents"]].get("/V"), "50")
        self.assertEqual(fields[FIELD_MAP["line14_dollars"]].get("/V"), "13")
        self.assertEqual(fields[FIELD_MAP["line14_cents"]].get("/V"), "50")
        self.assertEqual(fields[FIELD_MAP["month1_dollars"]].get("/V"), "630")
        self.assertEqual(fields[FIELD_MAP["voucher_amount_dollars"]].get("/V"), "13")
        self.assertEqual(fields[FIELD_MAP["voucher_amount_cents"]].get("/V"), "50")
        self.assertEqual(fields[FIELD_MAP["print_name"]].get("/V"), "Pat Doe")

        def widgets():
            for page_index, page in enumerate(reader.pages, start=1):
                for annot in page.get("/Annots") or []:
                    annot = annot.get_object()
                    name = str(annot.get("/T") or "")
                    if name:
                        yield page_index, name, annot

        seen = {}
        for page_index, name, annot in widgets():
            seen.setdefault((page_index, name), annot)
        self.assertEqual(seen[(1, "c1_1[0]")].get("/AS"), "/1")
        self.assertEqual(seen[(2, "c2_1[1]")].get("/AS"), "/2")
        self.assertEqual(seen[(3, "c4_1[0]")].get("/AS"), "/1")
        self.assertEqual(seen[(1, "f1_13[0]")].get("/V"), "4000")
        # Widgets carry generated appearance streams so viewers display the values.
        self.assertIsNotNone(seen[(1, "f1_13[0]")].get("/AP"))
        self.assertIsNotNone(seen[(1, "c1_1[0]")].get("/AP"))
        # The same short names on other pages (name, EIN) are filled on each page too.
        self.assertEqual(seen[(2, "f1_3[0]")].get("/V"), "Synthetic Employer LLC")
        self.assertEqual(seen[(3, "f1_3[0]")].get("/V"), "Synthetic Employer LLC")
        self.assertEqual(seen[(1, "f1_1[0]")].get("/V"), "12")
        self.assertEqual(seen[(1, "f1_2[0]")].get("/V"), "3456789")
        self.assertEqual(seen[(2, "f1_2[0]")].get("/V"), "3456789")
        self.assertEqual(seen[(3, "f1_2[0]")].get("/V"), "3456789")

    def test_unknown_field_is_refused_by_helper(self):
        folder = self._form_folder()
        with self.assertRaises(irs_forms.IrsFormError):
            irs_forms.fill_form("941", {"not.a.field": "x"},
                                Path(self.folder.name) / "bad.pdf", folder=folder)
        self.assertFalse((Path(self.folder.name) / "bad.pdf").exists())


if __name__ == "__main__":
    unittest.main()
