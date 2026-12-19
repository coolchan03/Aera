"""Draft tax form worksheets from saved records: setup, W-2/W-3 rows, 1099-NEC rows, MISC, PDFs."""
import io
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import tax_forms, vendor_tax_store
from aera.party_book import create_document, record_payment, save_party
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeResult, PayRun
from aera.records_store import encode_records
from aera.storage import CompanyStore
from aera.tax_forms import TaxFormError

VENDOR = {"kind": "vendor", "name": "Synthetic Vendor", "address": "9 Vendor Way", "email": "",
          "phone": "", "default_terms": ""}
CUSTOMER = dict(VENDOR, kind="customer", name="Synthetic Customer")
INFO = {"employer_name": "Synthetic Employer LLC", "employer_address": "1 Main St, Testville TX 70000",
        "employer_ein": "12-3456789", "state_id": "TX-12345", "contact_name": "Pat Doe",
        "contact_phone": "555-0100", "contact_email": "pat@example.invalid"}


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    return CompanyStore(path)


def result(employee_id="E-1", name="Synthetic Employee", state="TX", gross="2000.00",
           pretax="0.00", posttax="0.00", fica_wages="2000.00", income_tax="120.50",
           state_income_tax="0.00", ss_employee="124.00", medicare_employee="29.00",
           additional_medicare="0.00", net_pay="1726.50"):
    return EmployeeResult(employee_id=employee_id, name=name, state=state, gross=D(gross),
                          pretax=D(pretax), posttax=D(posttax), fica_wages=D(fica_wages),
                          income_tax=D(income_tax), state_income_tax=D(state_income_tax),
                          ss_employee=D(ss_employee), medicare_employee=D(medicare_employee),
                          additional_medicare=D(additional_medicare), ss_employer=D(ss_employee),
                          medicare_employer=D(medicare_employee), futa_employer=D("0.00"),
                          net_pay=D(net_pay))


def save_run(store, run_id, day, results):
    run = PayRun(run_id, day, day.year, "Preparer A", "approved", "Approver B", tuple(results))
    save_pay_run(store, run)


def extracted_text(pdf_bytes):
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover
        raise unittest.SkipTest("pypdf is not installed")
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf_bytes)).pages)


class FormInfoTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)

    def test_default_empty_and_save_round_trip(self):
        self.assertEqual(tax_forms.load_form_info(self.store), {})
        saved = tax_forms.save_form_info(self.store, dict(INFO, employer_ein="123456789"))
        self.assertEqual(saved["employer_ein"], "12-3456789")
        self.assertEqual(saved["employer_name"], "Synthetic Employer LLC")
        self.assertEqual(tax_forms.load_form_info(self.store), saved)

    def test_validation_refusals_save_nothing(self):
        for bad in ({"employer_name": "", "employer_ein": "12-3456789"},
                    {"employer_name": "X", "employer_ein": "12345"},
                    {"employer_name": "X", "employer_ein": "12-34567a9"},
                    {"employer_name": "X", "employer_ein": "12-3456789", "contact_email": "nope"},
                    {"employer_name": "X", "employer_ein": "12-3456789", "extra": "1"},
                    {"employer_name": "X" * 121, "employer_ein": "12-3456789"}):
            with self.assertRaises(TaxFormError):
                tax_forms.save_form_info(self.store, bad)
            self.assertEqual(tax_forms.load_form_info(self.store), {})
        with self.assertRaises(TaxFormError):
            tax_forms.save_form_info(self.store, "not fields")

    def test_damaged_saved_setup_refused(self):
        self.store.save_records(encode_records({"tax_form_info": {"employer_name": 5}}))
        with self.assertRaisesRegex(TaxFormError, "could not be read"):
            tax_forms.load_form_info(self.store)
        self.store.save_records(encode_records({"tax_form_info": {"employer_name": "X"}}))
        with self.assertRaisesRegex(TaxFormError, "unexpected shape"):
            tax_forms.load_form_info(self.store)


class W2W3Tests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)

    def test_rows_sum_across_runs_and_apply_formulas(self):
        save_run(self.store, "RUN-1", date(2026, 1, 15),
                 [result(gross="2000.00", pretax="100.00", fica_wages="1900.00", income_tax="120.50",
                         ss_employee="117.80", medicare_employee="27.55", additional_medicare="1.00",
                         net_pay="1633.15"),
                  result("E-2", "Synthetic Other", "FL", gross="1000.00", fica_wages="1000.00",
                         income_tax="50.00", ss_employee="62.00", medicare_employee="14.50",
                         state_income_tax="3.25", net_pay="870.25")])
        save_run(self.store, "RUN-2", date(2026, 2, 15),
                 [result(gross="1000.00", pretax="50.00", fica_wages="950.00", income_tax="30.00",
                         ss_employee="58.90", medicare_employee="13.78", net_pay="847.32")])
        save_run(self.store, "RUN-OLD", date(2025, 12, 15), [result(gross="9999.00")])
        data = tax_forms.w2_rows(self.store, "2026")
        self.assertEqual(data["ss_wage_base"], D("184500.00"))
        rows = {r["employee_id"]: r for r in data["rows"]}
        self.assertEqual(sorted(rows), ["E-1", "E-2"])
        one = rows["E-1"]["boxes"]
        self.assertEqual(one["1"], D("2850.00"))  # 3000 gross - 150 pretax
        self.assertEqual(one["2"], D("150.50"))
        self.assertEqual(one["3"], D("2850.00"))
        self.assertEqual(one["4"], D("176.70"))
        self.assertEqual(one["5"], D("2850.00"))
        self.assertEqual(one["6"], D("42.33"))  # 27.55 + 1.00 + 13.78
        self.assertEqual(one["15"], "TX")
        self.assertEqual(one["16"], D("2850.00"))
        self.assertEqual(one["17"], D("0.00"))
        self.assertEqual(rows["E-2"]["boxes"]["15"], "FL")
        self.assertEqual(rows["E-2"]["boxes"]["17"], D("3.25"))

    def test_box3_capped_at_sourced_wage_base_and_uncapped_without_one(self):
        save_run(self.store, "RUN-BIG", date(2026, 6, 30),
                 [result(employee_id="E-9", gross="200000.00", fica_wages="200000.00",
                         ss_employee="11439.00", medicare_employee="2900.00", net_pay="180000.00")])
        capped = tax_forms.w2_rows(self.store, 2026)["rows"][0]
        self.assertEqual(capped["boxes"]["3"], D("184500.00"))
        self.assertTrue(any("capped" in note for note in capped["warnings"]))
        save_run(self.store, "RUN-2025", date(2025, 6, 30),
                 [result(employee_id="E-8", gross="20000.00", fica_wages="20000.00")])
        data = tax_forms.w2_rows(self.store, 2025)
        self.assertIsNone(data["ss_wage_base"])
        self.assertEqual(data["rows"][0]["boxes"]["3"], D("20000.00"))
        self.assertTrue(any("not capped" in note for note in data["warnings"]))

    def test_multistate_employee_flags_and_blanks_state_boxes(self):
        save_run(self.store, "RUN-M1", date(2026, 3, 1), [result(state="TX", state_income_tax="1.00")])
        save_run(self.store, "RUN-M2", date(2026, 4, 1), [result(state="FL", state_income_tax="2.00")])
        row = tax_forms.w2_rows(self.store, 2026)["rows"][0]
        self.assertEqual(row["state"], "MULTI")
        self.assertEqual(row["boxes"]["15"], "MULTI")
        self.assertIsNone(row["boxes"]["16"])
        self.assertIsNone(row["boxes"]["17"])
        self.assertTrue(any("more than one state" in note for note in row["warnings"]))
        summary = tax_forms.w3_summary(self.store, 2026)
        self.assertEqual(summary["boxes"]["16"], D("0.00"))
        self.assertEqual(summary["boxes"]["17"], D("0.00"))

    def test_w3_totals_and_empty_year(self):
        save_run(self.store, "RUN-1", date(2026, 1, 15), [result(gross="2000.00", income_tax="120.50")])
        save_run(self.store, "RUN-2", date(2026, 2, 15),
                 [result("E-2", "Synthetic Other", "FL", gross="1000.00", income_tax="50.00",
                         state_income_tax="3.25")])
        summary = tax_forms.w3_summary(self.store, 2026)
        self.assertEqual(summary["form_count"], 2)
        self.assertEqual(summary["boxes"]["1"], D("3000.00"))
        self.assertEqual(summary["boxes"]["2"], D("170.50"))
        self.assertEqual(summary["boxes"]["4"], D("248.00"))
        self.assertEqual(summary["boxes"]["17"], D("3.25"))
        empty = tax_forms.w3_summary(self.store, 2024)
        self.assertEqual((empty["form_count"], empty["boxes"]["1"]), (0, D("0.00")))
        with self.assertRaisesRegex(TaxFormError, "Year must be"):
            tax_forms.w2_rows(self.store, "nope")

    def test_damaged_pay_runs_refused(self):
        self.store.save_records('{"schema_version": 1, "pay_runs": [{"bogus": 1}]}')
        with self.assertRaises(TaxFormError):
            tax_forms.w2_rows(self.store, 2026)


class NecMiscTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        self.vend = save_party(self.store, VENDOR)["id"]
        self.vend2 = save_party(self.store, dict(VENDOR, name="Synthetic Two"))["id"]
        self.vend3 = save_party(self.store, dict(VENDOR, name="Synthetic Three"))["id"]
        self.cust = save_party(self.store, CUSTOMER)["id"]

    def test_nec_rows_include_only_eligible_with_positive_paid(self):
        vendor_tax_store.set_eligibility(self.store, self.vend, True, "independent contractor")
        vendor_tax_store.set_eligibility(self.store, self.vend3, True, "royalties")
        bill = create_document(self.store, "AP", self.vend, "500.00", "2026-01-05")
        record_payment(self.store, bill, "200.00", "2026-03-10")
        record_payment(self.store, bill, "100.00", "2026-04-11")
        bill2 = create_document(self.store, "AP", self.vend2, "60.00", "2026-02-01")
        record_payment(self.store, bill2, "60.00", "2026-02-15")
        bill_old = create_document(self.store, "AP", self.vend, "90.00", "2025-12-01")
        record_payment(self.store, bill_old, "90.00", "2025-12-20")
        data = tax_forms.nec_rows(self.store, 2026)
        self.assertEqual(len(data["rows"]), 1)
        row = data["rows"][0]
        self.assertEqual((row["party_id"], row["box_1a"]), (self.vend, D("300.00")))
        self.assertEqual(row["name"], "Synthetic Vendor")
        self.assertEqual(data["skipped_not_eligible"], 1)
        self.assertEqual(data["skipped_zero"], 1)
        old = tax_forms.nec_rows(self.store, 2025)["rows"]
        self.assertEqual([(r["party_id"], r["box_1a"]) for r in old], [(self.vend, D("90.00"))])

    def test_misc_box_validation(self):
        clean = tax_forms.validate_misc_boxes({"17": "12-3456789", "1": "500", "13b": "1510",
                                               "4": "", "2": None})
        self.assertEqual(clean, {"1": D("500.00"), "17": "12-3456789", "13b": "1510"})
        for bad in ({"99": "1.00"}, {"1": "-5"}, {"1": "abc"}, {"1": ""}, {}, {"13b": "x" * 41},
                    "not a dict"):
            with self.assertRaises(TaxFormError):
                tax_forms.validate_misc_boxes(bad)


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        tax_forms.save_form_info(self.store, INFO)
        save_run(self.store, "RUN-1", date(2026, 1, 15),
                 [result(gross="2000.00", pretax="100.00", fica_wages="1900.00", income_tax="120.50",
                         ss_employee="117.80", medicare_employee="27.55", additional_medicare="1.00",
                         net_pay="1633.15")])
        save_run(self.store, "RUN-M1", date(2026, 3, 1), [result("E-2", "Synthetic Multi", "TX")])
        save_run(self.store, "RUN-M2", date(2026, 4, 1), [result("E-2", "Synthetic Multi", "FL")])
        self.vend = save_party(self.store, VENDOR)["id"]
        vendor_tax_store.set_eligibility(self.store, self.vend, True, "contractor")
        bill = create_document(self.store, "AP", self.vend, "700.00", "2026-01-05")
        record_payment(self.store, bill, "700.00", "2026-03-10")

    def test_w2_pdf_is_draft_and_shows_boxes_and_typed_fields(self):
        info = tax_forms.load_form_info(self.store)
        rows = {r["employee_id"]: r for r in tax_forms.w2_rows(self.store, 2026)["rows"]}
        pdf = tax_forms.w2_pdf(info, rows["E-1"], {"ssn": "123-45-6789",
                                                   "address": "2 Elm St, Testville TX"}, "2026")
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = extracted_text(pdf)
        self.assertIn("DRAFT worksheet, not an official form and not for filing", text)
        self.assertIn("Form W-2 draft worksheet - 2026", text)
        self.assertIn("Synthetic Employer LLC", text)
        self.assertIn("12-3456789", text)
        self.assertIn("123-45-6789", text)
        self.assertIn("1900.00", text)
        self.assertIn("120.50", text)
        self.assertIn("not tracked in this version", text)
        self.assertNotIn("999", text)

    def test_w2_pdf_multi_state_and_setup_required(self):
        info = tax_forms.load_form_info(self.store)
        rows = {r["employee_id"]: r for r in tax_forms.w2_rows(self.store, 2026)["rows"]}
        pdf = tax_forms.w2_pdf(info, rows["E-2"], {}, 2026)
        text = extracted_text(pdf)
        self.assertIn("MULTI", text)
        self.assertIn("not calculated (multiple states)", text)
        with self.assertRaisesRegex(TaxFormError, "Employer name"):
            tax_forms.w2_pdf({}, rows["E-1"], {}, 2026)
        with self.assertRaisesRegex(TaxFormError, "unknown fields"):
            tax_forms.w2_pdf(info, rows["E-1"], {"bogus": "x"}, 2026)

    def test_w3_and_nec_and_misc_pdfs(self):
        info = tax_forms.load_form_info(self.store)
        summary = tax_forms.w3_summary(self.store, 2026)
        w3 = extracted_text(tax_forms.w3_pdf(info, summary, 2026))
        self.assertIn("Form W-3 draft worksheet - 2026", w3)
        self.assertIn("DRAFT worksheet", w3)
        self.assertIn("Total number of Forms W-2", w3)
        self.assertIn("Boxes not tracked in this version", w3)

        row = tax_forms.nec_rows(self.store, 2026)["rows"][0]
        nec = extracted_text(tax_forms.nec_pdf(
            info, row, {"recipient_name": "", "recipient_address": "9 Vendor Way", "tin": "98-7654321",
                        "state": "in", "state_id": "ST-1", "state_tax_withheld": "12.00",
                        "state_income": "700.00"}, 2026))
        self.assertIn("Form 1099-NEC draft worksheet - 2026", nec)
        self.assertIn("700.00", nec)
        self.assertIn("98-7654321", nec)
        self.assertIn("not tracked in this version", nec)
        self.assertIn("12.00", nec)
        with self.assertRaisesRegex(TaxFormError, "two-letter"):
            tax_forms.nec_pdf(info, row, {"state": "Indiana"}, 2026)

        misc = extracted_text(tax_forms.misc_pdf(
            info, {"recipient_name": "Synthetic Recipient", "recipient_address": "3 Oak Rd",
                   "tin": "11-1111111"},
            {"1": "1250.00", "3": "40.5", "13b": "1510"}, {"16": "10.00", "17": "ST-9", "18": "999.00"},
            2026))
        self.assertIn("Form 1099-MISC draft worksheet - 2026", misc)
        self.assertIn("1250.00", misc)
        self.assertIn("Synthetic Recipient", misc)
        self.assertIn("Rents", misc)
        self.assertIn("1510", misc)
        self.assertIn("ST-9", misc)
        with self.assertRaisesRegex(TaxFormError, "Recipient name"):
            tax_forms.misc_pdf(info, {"recipient_name": ""}, {"1": "10.00"}, None, 2026)
        with self.assertRaisesRegex(TaxFormError, "twice"):
            tax_forms.misc_pdf(info, {"recipient_name": "X"}, {"16": "10.00"}, {"16": "11.00"}, 2026)
        # Same value given in both places is accepted.
        same = tax_forms.misc_pdf(info, {"recipient_name": "X"}, {"16": "10.00"},
                                  {"16": "10"}, 2026)
        self.assertTrue(same.startswith(b"%PDF"))
