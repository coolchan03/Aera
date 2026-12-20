"""Official 2026 Form 940 fill: line formulas, inputs, refusals and PDF filling."""
import logging
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import irs_form_940, irs_forms, tax_forms
from aera.irs_form_940 import FIELD_MAP, IrsForm940Error, fields_940, fill_940_pdf
from aera.payroll_run_store import save_pay_run
from aera.payroll_v1 import EmployeeResult, PayRun
from aera.storage import CompanyStore

INFO = {"employer_name": "Synthetic Employer LLC", "employer_address": "1 Main St, Testville TX 70000",
        "employer_ein": "12-3456789", "state_id": "TX-12345", "contact_name": "Pat Doe",
        "contact_phone": "555-0100", "contact_email": "pat@example.invalid"}


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic native bytes")
    store = CompanyStore(path)
    tax_forms.save_form_info(store, dict(INFO))
    return store


def result(employee_id="E-1", gross="4000.00", pretax="0.00", fica_wages="4000.00",
           futa="24.00"):
    return EmployeeResult(employee_id=employee_id, name=f"Synthetic {employee_id}", state="TX",
                          gross=D(gross), pretax=D(pretax), posttax=D("0.00"),
                          fica_wages=D(fica_wages), income_tax=D("0.00"), state_income_tax=D("0.00"),
                          ss_employee=D("0.00"), medicare_employee=D("0.00"), additional_medicare=D("0.00"),
                          ss_employer=D("0.00"), medicare_employer=D("0.00"), futa_employer=D(futa),
                          net_pay=D(gross) - D(pretax))


def save_run(store, run_id, day, results):
    save_pay_run(store, PayRun(run_id, day, day.year, "Preparer A", "approved", "Approver B",
                               tuple(results)))


def folder_for_form(test):
    cached = Path("/tmp/irs/f940.pdf")
    if cached.is_file():
        return "/tmp/irs"
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    try:
        irs_forms.check_form("940", folder=folder.name)
    except irs_forms.IrsFormError:
        raise unittest.SkipTest("official Form 940 PDF is not available offline")
    return folder.name


def standard_store(test):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    store = new_store(folder.name)
    # E-1: 3800 + 4000 = 7800 FICA wages; FUTA tax 22.80 + 19.20 = 42.00 on 7000 taxable.
    save_run(store, "RUN-1", date(2026, 2, 15), [result(gross="4000.00", pretax="200.00",
                                                          fica_wages="3800.00", futa="22.80")])
    save_run(store, "RUN-2", date(2026, 5, 15), [result(gross="4000.00", fica_wages="4000.00",
                                                          futa="19.20")])
    # E-2: 1000 in Q4.
    save_run(store, "RUN-3", date(2026, 11, 15), [result("E-2", gross="1000.00",
                                                           fica_wages="1000.00", futa="6.00")])
    save_run(store, "RUN-OLD", date(2025, 12, 15), [result("E-OLD", gross="9999.00",
                                                             fica_wages="9999.00", futa="42.00")])
    return store


def amount(mapping, prefix):
    dollars = mapping.get(FIELD_MAP[f"{prefix}_dollars"])
    cents = mapping.get(FIELD_MAP[f"{prefix}_cents"])
    if dollars is None and cents is None:
        return None
    return f"{dollars}.{cents}"


class FieldFormulaTests(unittest.TestCase):
    def setUp(self):
        self.store = standard_store(self)

    def test_field_map_names_exist_in_official_pdf(self):
        folder = folder_for_form(self)
        from pypdf import PdfReader
        available = PdfReader(str(Path(folder) / "f940.pdf")).get_fields() or {}
        for semantic, name in FIELD_MAP.items():
            self.assertIn(name, available, semantic)
            self.assertTrue(name.startswith("topmostSubform[0].Page"), semantic)

    def test_lines_from_saved_runs(self):
        mapping, warnings = fields_940(self.store, 2026)
        self.assertEqual(mapping[FIELD_MAP["ein_part1"]], "12")
        self.assertEqual(mapping[FIELD_MAP["ein_part2"]], "3456789")
        self.assertEqual(mapping[FIELD_MAP["name"]], "Synthetic Employer LLC")
        self.assertEqual(mapping[FIELD_MAP["page2_ein_part1"]], "12")
        self.assertEqual(mapping[FIELD_MAP["page2_ein_part2"]], "3456789")
        self.assertEqual(mapping[FIELD_MAP["page2_name"]], "Synthetic Employer LLC")
        self.assertEqual(mapping[FIELD_MAP["address"]], INFO["employer_address"])
        self.assertEqual(amount(mapping, "line_3"), "9000.00")
        self.assertEqual(amount(mapping, "line_4"), "200.00")
        self.assertEqual(amount(mapping, "line_5"), "800.00")
        self.assertEqual(amount(mapping, "line_6"), "1000.00")
        self.assertEqual(amount(mapping, "line_7"), "8000.00")
        self.assertEqual(amount(mapping, "line_8"), "48.00")
        self.assertEqual(amount(mapping, "line_12"), "48.00")
        for prefix in ("line_9", "line_10", "line_11", "line_13", "line_14", "line_15a",
                       "line_16a", "line_17"):
            self.assertIsNone(amount(mapping, prefix), prefix)
        for checkbox in ("line_1b", "line_2", "line_4a", "line_4b", "line_4c", "line_4d", "line_4e"):
            self.assertNotIn(FIELD_MAP[checkbox], mapping)
        self.assertTrue(any("4a to 4e" in note for note in warnings))
        self.assertTrue(any("signature and date are not filled" in note for note in warnings))
        # Line 12 is at or below 500, so Part 5 stays blank.
        self.assertFalse(any("part 5" in note.lower() for note in warnings))

    def test_futa_mismatch_warning(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = new_store(folder.name)
        save_run(store, "R1", date(2026, 1, 10), [result(gross="1000.00", fica_wages="1000.00",
                                                           futa="9.99")])
        mapping, warnings = fields_940(store, 2026)
        self.assertEqual(amount(mapping, "line_8"), "6.00")
        self.assertTrue(any("difference" in note for note in warnings))

    def test_deposits_balance_due_and_overpayment(self):
        mapping, _ = fields_940(self.store, 2026, deposits="20.00")
        self.assertEqual(amount(mapping, "line_13"), "20.00")
        self.assertEqual(amount(mapping, "line_14"), "28.00")
        self.assertIsNone(amount(mapping, "line_15a"))
        mapping, _ = fields_940(self.store, 2026, deposits="48.00")
        self.assertIsNone(amount(mapping, "line_14"))
        self.assertIsNone(amount(mapping, "line_15a"))
        mapping, _ = fields_940(self.store, 2026, deposits="60.00")
        self.assertIsNone(amount(mapping, "line_14"))
        self.assertEqual(amount(mapping, "line_15a"), "12.00")
        self.assertNotIn(FIELD_MAP["line_15b_refund"], mapping)

    def test_overpayment_choice_and_bank_details(self):
        state = {"overpayment_choice": "refund", "routing_number": "021000021",
                 "account_number": "12345678", "account_type": "checking"}
        mapping, _ = fields_940(self.store, 2026, deposits="60.00", state_inputs=state)
        self.assertEqual(mapping[FIELD_MAP["line_15b_refund"]], "/2")
        self.assertEqual(mapping[FIELD_MAP["line_15c_routing"]], "021000021")
        self.assertEqual(mapping[FIELD_MAP["line_15e_account"]], "12345678")
        self.assertEqual(mapping[FIELD_MAP["line_15d_checking"]], "/1")
        mapping, _ = fields_940(self.store, 2026, deposits="60.00",
                                state_inputs={"overpayment_choice": "apply"})
        self.assertEqual(mapping[FIELD_MAP["line_15b_apply"]], "/1")
        mapping, _ = fields_940(self.store, 2026, deposits="60.00",
                                state_inputs={"overpayment_choice": "refund",
                                              "routing_number": "021000021",
                                              "account_number": "12345678",
                                              "account_type": "savings"})
        self.assertEqual(mapping[FIELD_MAP["line_15d_savings"]], "/2")
        with self.assertRaises(IrsForm940Error):
            fields_940(self.store, 2026, deposits="60.00",
                       state_inputs={"overpayment_choice": "refund", "routing_number": "021000021"})
        with self.assertRaises(IrsForm940Error):
            fields_940(self.store, 2026, deposits="60.00",
                       state_inputs={"overpayment_choice": "apply", "routing_number": "021000021",
                                     "account_number": "12345678", "account_type": "checking"})
        with self.assertRaises(IrsForm940Error):
            fields_940(self.store, 2026, deposits="20.00",
                       state_inputs={"overpayment_choice": "apply"})

    def test_state_inputs(self):
        mapping, _ = fields_940(self.store, 2026, state_inputs={"single_state": "tx"})
        self.assertEqual(mapping[FIELD_MAP["line_1a_first"]], "T")
        self.assertEqual(mapping[FIELD_MAP["line_1a_second"]], "X")
        mapping, _ = fields_940(self.store, 2026, state_inputs={"multi_state": True})
        self.assertEqual(mapping[FIELD_MAP["line_1b"]], "/1")
        mapping, _ = fields_940(self.store, 2026, state_inputs={"all_excluded": True})
        # 8000 x 0.054 = 432.00; line 12 = 48.00 + 432.00.
        self.assertEqual(amount(mapping, "line_9"), "432.00")
        self.assertEqual(amount(mapping, "line_12"), "480.00")
        mapping, _ = fields_940(self.store, 2026, state_inputs={"line_10": "5.00"})
        self.assertEqual(amount(mapping, "line_10"), "5.00")
        self.assertEqual(amount(mapping, "line_12"), "53.00")
        mapping, _ = fields_940(self.store, 2026,
                                state_inputs={"credit_reduction": True,
                                              "credit_reduction_amount": "10.50"})
        self.assertEqual(mapping[FIELD_MAP["line_2"]], "/1")
        self.assertEqual(amount(mapping, "line_11"), "10.50")
        self.assertEqual(amount(mapping, "line_12"), "58.50")
        mapping, warnings = fields_940(self.store, 2026, state_inputs={"credit_reduction": True})
        self.assertEqual(mapping[FIELD_MAP["line_2"]], "/1")
        self.assertIsNone(amount(mapping, "line_11"))
        self.assertIsNone(amount(mapping, "line_12"))
        self.assertTrue(any("Schedule A" in note for note in warnings))

    def test_return_type_checkboxes(self):
        mapping, _ = fields_940(self.store, 2026,
                                state_inputs={"return_type": ["amended", "final"]})
        self.assertEqual(mapping[FIELD_MAP["type_amended"]], "/Report1")
        self.assertEqual(mapping[FIELD_MAP["type_final"]], "/Report4")
        self.assertNotIn(FIELD_MAP["type_successor"], mapping)

    def test_signer_and_designee(self):
        mapping, warnings = fields_940(self.store, 2026, signer={
            "printed_name": "Pat Doe", "title": "Manager", "phone": "555-0100"})
        self.assertEqual(mapping[FIELD_MAP["signer_printed_name"]], "Pat Doe")
        self.assertEqual(mapping[FIELD_MAP["signer_title"]], "Manager")
        self.assertEqual(mapping[FIELD_MAP["signer_phone"]], "555-0100")
        self.assertNotIn(FIELD_MAP["designee_yes"], mapping)
        self.assertNotIn(FIELD_MAP["designee_no"], mapping)
        mapping, _ = fields_940(self.store, 2026, signer={
            "designee_yes": True, "designee_name": "Dana Roe", "designee_phone": "555-0199",
            "designee_pin": "12345"})
        self.assertEqual(mapping[FIELD_MAP["designee_yes"]], "/1")
        self.assertEqual(mapping[FIELD_MAP["designee_name"]], "Dana Roe")
        self.assertEqual(mapping[FIELD_MAP["designee_phone"]], "555-0199")
        self.assertEqual(mapping[FIELD_MAP["designee_pin"]], "12345")
        mapping, _ = fields_940(self.store, 2026, signer={"designee_yes": False})
        self.assertEqual(mapping[FIELD_MAP["designee_no"]], "/2")

    def test_part_5_filled_when_over_500_and_matches(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = new_store(folder.name)
        results = [result(f"E-{n:02d}", gross="7000.00", fica_wages="7000.00", futa="42.00")
                   for n in range(1, 13)]
        save_run(store, "BIG-1", date(2026, 3, 31), results)
        mapping, warnings = fields_940(store, 2026)
        self.assertEqual(amount(mapping, "line_7"), "84000.00")
        self.assertEqual(amount(mapping, "line_8"), "504.00")
        self.assertEqual(amount(mapping, "line_12"), "504.00")
        self.assertEqual(amount(mapping, "line_16a"), "504.00")
        self.assertIsNone(amount(mapping, "line_16b"))
        self.assertIsNone(amount(mapping, "line_16c"))
        self.assertIsNone(amount(mapping, "line_16d"))
        self.assertEqual(amount(mapping, "line_17"), "504.00")
        self.assertFalse(any("Part 5" in note for note in warnings))

    def test_part_5_left_blank_when_line_12_differs(self):
        mapping, warnings = fields_940(self.store, 2026,
                                       state_inputs={"credit_reduction": True,
                                                     "credit_reduction_amount": "500.00"})
        self.assertEqual(amount(mapping, "line_12"), "548.00")
        self.assertIsNone(amount(mapping, "line_16a"))
        self.assertIsNone(amount(mapping, "line_17"))
        self.assertTrue(any("Part 5" in note for note in warnings))

    def test_refusals(self):
        for bad_year in (2025, 2027, True, "2026", None):
            with self.assertRaises(IrsForm940Error):
                fields_940(self.store, bad_year)
        cases = [
            ({"deposits": "-1.00"}, {}),
            ({"deposits": "abc"}, {}),
            ({}, {"unknown": 1}),
            ({}, {"single_state": "Texas"}),
            ({}, {"single_state": "TX", "multi_state": True}),
            ({}, {"all_excluded": True, "line_10": "5.00"}),
            ({}, {"all_excluded": True, "credit_reduction": True}),
            ({}, {"credit_reduction_amount": "5.00"}),
            ({}, {"credit_reduction": True, "credit_reduction_amount": "-5.00"}),
            ({}, {"return_type": ["other"]}),
            ({}, {"return_type": "amended"}),
            ({}, {"overpayment_choice": "cash"}),
            ({}, {"routing_number": "12345"}),
            ({}, {"account_type": "checking"}),
            ({}, {"routing_number": "021000021", "account_number": "123",
                  "account_type": "checking"}),
        ]
        for kwargs, state in cases:
            with self.assertRaises(IrsForm940Error, msg=repr((kwargs, state))):
                fields_940(self.store, 2026, state_inputs=state or None, **kwargs)
        for signer in ({"extra": "x"}, {"designee_yes": True},
                       {"designee_yes": False, "designee_name": "X"},
                       {"designee_yes": True, "designee_name": "X", "designee_pin": "123"},
                       {"designee_yes": "yes"}):
            with self.assertRaises(IrsForm940Error, msg=repr(signer)):
                fields_940(self.store, 2026, signer=signer)

    def test_missing_setup_or_runs_refused(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = CompanyStore(Path(folder.name) / "empty.aera")
        CompanyStore.create(Path(folder.name) / "empty.aera", {"company_id": str(uuid4())},
                            b"synthetic native bytes")
        with self.assertRaises(IrsForm940Error):
            fields_940(store, 2026)
        tax_forms.save_form_info(store, dict(INFO))
        with self.assertRaises(IrsForm940Error):
            fields_940(store, 2026)
        save_run(store, "OLD", date(2025, 5, 1), [result()])
        with self.assertRaises(IrsForm940Error):
            fields_940(store, 2026)


class FillPdfTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = standard_store(self)
        self.forms = folder_for_form(self)

    def test_fill_official_pdf_and_read_back(self):
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        from pypdf import PdfReader
        out = Path(self.folder.name) / "940-filled.pdf"
        result_path = fill_940_pdf(self.store, 2026, out, folder=self.forms, deposits="20.00",
                                   state_inputs={"single_state": "TX", "return_type": ["amended"]},
                                   signer={"printed_name": "Pat Doe", "title": "Manager",
                                           "phone": "555-0100"})
        self.assertEqual(Path(result_path), out.resolve())
        reader = PdfReader(str(out))
        fields = reader.get_fields() or {}
        self.assertEqual(fields[FIELD_MAP["ein_part1"]]["/V"], "12")
        self.assertEqual(fields[FIELD_MAP["ein_part2"]]["/V"], "3456789")
        self.assertEqual(fields[FIELD_MAP["line_3_dollars"]]["/V"], "9000")
        self.assertEqual(fields[FIELD_MAP["line_3_cents"]]["/V"], "00")
        self.assertEqual(fields[FIELD_MAP["line_8_dollars"]]["/V"], "48")
        self.assertEqual(fields[FIELD_MAP["line_14_dollars"]]["/V"], "28")
        self.assertEqual(fields[FIELD_MAP["line_14_cents"]]["/V"], "00")
        self.assertEqual(fields[FIELD_MAP["line_1a_first"]]["/V"], "T")
        self.assertEqual(fields[FIELD_MAP["line_1a_second"]]["/V"], "X")
        self.assertEqual(fields[FIELD_MAP["type_amended"]]["/V"], "/Report1")
        self.assertEqual(fields[FIELD_MAP["signer_printed_name"]]["/V"], "Pat Doe")
        self.assertEqual(fields[FIELD_MAP["page2_name"]]["/V"], "Synthetic Employer LLC")
        # A text widget has a generated appearance stream.
        from pypdf.generic import IndirectObject

        def res(obj):
            return obj.get_object() if isinstance(obj, IndirectObject) else obj
        found = False
        for page in reader.pages[:1]:
            for annot in page.get("/Annots") or []:
                annot = res(annot)
                if annot.get("/T") == "f1_14[0]":
                    appearance = res(annot.get("/AP"))
                    self.assertIn("/N", appearance)
                    self.assertIn(b"Tj", res(appearance["/N"]).get_data())
                    found = True
        self.assertTrue(found)

    def test_fill_refusal_writes_nothing(self):
        out = Path(self.folder.name) / "never.pdf"
        with self.assertRaises(IrsForm940Error):
            fill_940_pdf(self.store, 2026, out, folder=self.forms, deposits="-5")
        self.assertFalse(out.exists())
        # Bad overpayment choice is refused and the file is not written.
        with self.assertRaises(IrsForm940Error):
            fill_940_pdf(self.store, 2026, out, folder=self.forms, deposits="20.00",
                         state_inputs={"overpayment_choice": "refund"})
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
