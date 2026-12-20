"""Official Form W-2 / W-3 filling from saved figures (synthetic data only)."""
import os
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import irs_form_w2
from aera.irs_forms import IrsFormError
from aera.irs_form_w2 import W2FormError

INFO = {"employer_name": "Synthetic Employer LLC",
        "employer_address": "1 Main St\nAustin, TX 78701",
        "employer_ein": "12-3456789", "state_id": "TX-12345"}
EMPLOYEE = {"ssn": "123-45-6789", "address": "5 Oak St\nAustin, TX 78701", "control_number": "C-1"}
BOXES = {"1": D("2000.00"), "2": D("120.50"), "3": D("2000.00"), "4": D("124.00"),
         "5": D("2000.00"), "6": D("29.00"), "15": "TX", "16": D("2000.00"), "17": D("0.00")}


def row(**changes):
    base = {"employee_id": "E-1", "name": "Jane Q Doe", "state": "TX", "states": ("TX",),
            "boxes": dict(BOXES), "warnings": (), "run_count": 1}
    base.update(changes)
    return base


def summary(**changes):
    base = {"year": 2026, "form_count": 1,
            "boxes": {"1": D("2000.00"), "2": D("120.50"), "3": D("2000.00"), "4": D("124.00"),
                      "5": D("2000.00"), "6": D("29.00"), "16": D("2000.00"), "17": D("0.00")},
            "warnings": (), "limits": ()}
    base.update(changes)
    return base


def offline(url, target):
    raise OSError("offline test")


def available_folder(kind, year):
    """A folder that already holds the matching official PDF for year, or None."""
    candidates = [os.environ.get("AERA_IRS_FORM_DIR", ""), "/tmp/irs2026", "/tmp/irs"]
    for folder in candidates:
        if not folder or not Path(folder).is_dir():
            continue
        try:
            irs_form_w2._find_form(kind, year, folder, fetch=offline)
            return folder
        except W2FormError:
            continue
    return None


class W2ValueTests(unittest.TestCase):
    def test_values_and_warnings(self):
        values, warnings = irs_form_w2.w2_values(row(), INFO, 2026, EMPLOYEE)
        self.assertEqual(values["employee_ssn"], "123-45-6789")
        self.assertEqual(values["employer_ein"], "12-3456789")
        self.assertEqual(values["control_number"], "C-1")
        self.assertEqual(values["box1"], "2000.00")
        self.assertEqual(values["box6"], "29.00")
        self.assertEqual(values["state"], "TX")
        self.assertEqual(values["employer_state_id"], "TX-12345")
        self.assertEqual(values["box16"], "2000.00")
        self.assertEqual(values["box17"], "0.00")
        self.assertEqual(values["first_name"], "Jane Q")
        self.assertEqual(values["last_name"], "Doe")
        self.assertEqual(values["suffix"], "")
        self.assertEqual(values["employer_name_address"],
                         "Synthetic Employer LLC\n1 Main St\nAustin, TX 78701")
        joined = " ".join(warnings)
        self.assertIn("Copy A is NOT filled", joined)
        self.assertIn("bottom form", joined)
        self.assertIn("Box 13", joined)
        self.assertIn("split", joined)

    def test_money_is_quantized_and_boxes_untracked_not_zero(self):
        values, _ = irs_form_w2.w2_values(row(), INFO, 2026, EMPLOYEE)
        self.assertEqual(values["box2"], "120.50")
        for key in ("box7", "box8", "box10", "box11"):
            self.assertNotIn(key, values)
        self.assertEqual(values["suffix"], "")

    def test_name_variants(self):
        cases = {
            "Doe, Jane Q": ("Jane Q", "Doe", ""),
            "Jane Doe Jr.": ("Jane", "Doe", "Jr."),
            "Cher": ("", "Cher", ""),
        }
        for name, expected in cases.items():
            values, _ = irs_form_w2.w2_values(row(name=name), INFO, 2026, EMPLOYEE)
            self.assertEqual((values["first_name"], values["last_name"], values["suffix"]), expected,
                             name)
        values, _ = irs_form_w2.w2_values(row(), INFO, 2026, dict(EMPLOYEE, first_name="J.",
                                                                  last_name="Smith", suffix="III"))
        self.assertEqual((values["first_name"], values["last_name"], values["suffix"]),
                         ("J.", "Smith", "III"))

    def test_multi_state_leaves_state_boxes_blank(self):
        boxes = dict(BOXES, **{"15": "MULTI", "16": None, "17": None})
        values, warnings = irs_form_w2.w2_values(row(boxes=boxes, state="MULTI"), INFO, 2026,
                                                EMPLOYEE)
        self.assertEqual(values["state"], "")
        self.assertEqual(values["box16"], "")
        self.assertEqual(values["box17"], "")
        self.assertNotIn("employer_state_id", values)
        self.assertTrue(any("more than one state" in text for text in warnings))

    def test_blank_employee_inputs_warn(self):
        values, warnings = irs_form_w2.w2_values(row(), INFO, 2026, {})
        self.assertEqual(values["employee_ssn"], "")
        joined = " ".join(warnings)
        self.assertIn("SSN is blank", joined)
        self.assertIn("address is blank", joined)

    def test_validation_refusals(self):
        with self.assertRaises(IrsFormError):
            irs_form_w2.w2_values(row(), INFO, 2025, EMPLOYEE)
        with self.assertRaises(ValueError):
            irs_form_w2.w2_values(row(), INFO, "2026.0", EMPLOYEE)
        for bad in (None, {}, {"employer_name": "X"}, {"employer_name": "X", "employer_ein": 5}):
            with self.assertRaises(W2FormError):
                irs_form_w2.w2_values(row(), bad, 2026, EMPLOYEE)
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(), INFO, 2026, {"unknown": "x"})
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(), INFO, 2026, {"ssn": 123})
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(), INFO, 2026, {"ssn": "1" * 21})
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values({"name": "Jane"}, INFO, 2026, EMPLOYEE)
        bad_boxes = dict(BOXES, **{"1": "2000.00"})
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(boxes=bad_boxes), INFO, 2026, EMPLOYEE)
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(boxes=dict(BOXES, **{"1": D("NaN")})), INFO, 2026, EMPLOYEE)
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(boxes=dict(BOXES, **{"1": D("-1.00")})), INFO, 2026, EMPLOYEE)
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(name=""), INFO, 2026, EMPLOYEE)
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(boxes=dict(BOXES, **{"15": "Texas"})), INFO, 2026, EMPLOYEE)
        with self.assertRaises(W2FormError):
            irs_form_w2.w2_values(row(), dict(INFO, employer_address="x" * 301), 2026, EMPLOYEE)

    def test_missing_pdf_is_refused_with_url_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "out.pdf"
            with self.assertRaises(W2FormError) as caught:
                irs_form_w2.fill_w2_pdf(row(), INFO, 2026, target, employee_fields=EMPLOYEE,
                                        folder=folder, fetch=offline)
            self.assertIn("fw2--2026.pdf", str(caught.exception))
            self.assertFalse(target.exists())
            with self.assertRaises(W2FormError) as caught:
                irs_form_w2.fill_w3_pdf(summary(), INFO, 2027, target, folder=folder, fetch=offline)
            self.assertIn("fw3.pdf", str(caught.exception))
            self.assertFalse(target.exists())


class W3ValueTests(unittest.TestCase):
    def test_values_and_warnings(self):
        values, warnings = irs_form_w2.w3_values(summary(), INFO, 2026)
        self.assertEqual(values["total_forms"], "1")
        self.assertEqual(values["employer_ein"], "12-3456789")
        self.assertEqual(values["employer_name"], "Synthetic Employer LLC")
        self.assertEqual(values["employer_address"], "1 Main St\nAustin, TX 78701")
        self.assertEqual(values["box1"], "2000.00")
        self.assertEqual(values["box16"], "2000.00")
        self.assertEqual(values["box17"], "0.00")
        self.assertNotIn("state", values)
        joined = " ".join(warnings)
        self.assertIn("Kind of payer", joined)
        self.assertIn("Box 15", joined)
        self.assertIn("signs", joined)

    def test_validation_refusals(self):
        with self.assertRaises(W2FormError):
            irs_form_w2.w3_values(summary(), INFO, 2024)
        with self.assertRaises(W2FormError):
            irs_form_w2.w3_values(summary(), {}, 2026)
        with self.assertRaises(W2FormError):
            irs_form_w2.w3_values({"form_count": 1}, INFO, 2026)
        with self.assertRaises(W2FormError):
            irs_form_w2.w3_values(summary(form_count=True), INFO, 2026)
        with self.assertRaises(W2FormError):
            irs_form_w2.w3_values(summary(form_count=-1), INFO, 2026)
        with self.assertRaises(W2FormError):
            irs_form_w2.w3_values(summary(boxes={"1": D("0")}), INFO, 2026)
        with self.assertRaises(W2FormError):
            irs_form_w2.w3_values(summary(boxes=dict(summary()["boxes"], **{"2": "1.00"})), INFO, 2026)


class OfficialPdfTests(unittest.TestCase):
    def test_field_maps_and_fill_when_pdf_available(self):
        try:
            import pypdf  # noqa: F401
        except ImportError:  # pragma: no cover
            raise unittest.SkipTest("pypdf is not installed")
        tested = 0
        for year in (2026, 2027):
            folder = available_folder("w2", year)
            if folder is None:
                continue
            mapping = irs_form_w2.field_map_w2(year, folder, fetch=offline)
            self.assertEqual(set(mapping), set(irs_form_w2.W2_FILLED_COPIES))
            for copy in mapping:
                self.assertEqual(set(mapping[copy]), set(irs_form_w2.FIELD_MAP_W2))
            for copy in mapping:
                for name in mapping[copy].values():
                    self.assertNotIn("CopyA", name)
            fields, warnings = irs_form_w2.fields_w2(row(), INFO, year, EMPLOYEE, folder=folder,
                                                     fetch=offline)
            values, _ = irs_form_w2.w2_values(row(), INFO, year, EMPLOYEE)
            filled = sum(1 for value in values.values() if value)
            self.assertEqual(len(fields), filled * len(irs_form_w2.W2_FILLED_COPIES))
            self.assertEqual(fields[mapping["B"]["box1"]], "2000.00")
            self.assertEqual(fields[mapping["B"]["employee_ssn"]], "123-45-6789")
            with tempfile.TemporaryDirectory() as out_dir:
                target = Path(out_dir) / "w2.pdf"
                written = irs_form_w2.fill_w2_pdf(row(), INFO, year, target, employee_fields=EMPLOYEE,
                                                  folder=folder, fetch=offline)
                self.assertEqual(written, target)
                self.assertTrue(target.read_bytes().startswith(b"%PDF"))
                from pypdf import PdfReader
                source_pages = len(PdfReader(str(Path(folder) / "fw2.pdf")).pages) \
                    if (Path(folder) / "fw2.pdf").is_file() else None
                reader = PdfReader(str(target))
                if source_pages is not None:
                    self.assertEqual(len(reader.pages), source_pages)
                readback = reader.get_fields() or {}
                for name, value in fields.items():
                    self.assertEqual(str(readback[name].get("/V")), value)
                for name, field in readback.items():
                    if "CopyA" in name or "Bottom" in name:
                        if field.get("/FT") == "/Tx":
                            self.assertIsNone(field.get("/V"), name)
                        else:
                            self.assertIn(str(field.get("/V")), ("None", "/Off"), name)
                self.assertTrue(any("Copy A is NOT filled" in text for text in warnings))
                tested += 1
        if not tested:
            self.skipTest("No cached official Form W-2 PDF for 2026/2027 is available offline")

    def test_fill_w3_when_pdf_available(self):
        try:
            from pypdf import PdfReader
        except ImportError:  # pragma: no cover
            raise unittest.SkipTest("pypdf is not installed")
        tested = 0
        for year in (2026, 2027):
            folder = available_folder("w3", year)
            if folder is None:
                continue
            mapping = irs_form_w2.field_map_w3(year, folder, fetch=offline)
            self.assertEqual(set(mapping), set(irs_form_w2.FIELD_MAP_W3))
            fields, warnings = irs_form_w2.fields_w3(summary(), INFO, year, folder=folder, fetch=offline)
            self.assertEqual(len(fields), len(irs_form_w2.FIELD_MAP_W3))
            with tempfile.TemporaryDirectory() as out_dir:
                target = Path(out_dir) / "w3.pdf"
                irs_form_w2.fill_w3_pdf(summary(), INFO, year, target, folder=folder, fetch=offline)
                readback = PdfReader(str(target)).get_fields() or {}
                for name, value in fields.items():
                    self.assertEqual(str(readback[name].get("/V")), value)
                self.assertEqual(readback[mapping["box1"]].get("/V"), "2000.00")
                self.assertEqual(readback[mapping["total_forms"]].get("/V"), "1")
            tested += 1
        if not tested:
            self.skipTest("No cached official Form W-3 PDF for 2026/2027 is available offline")

    def test_wrong_revision_pdf_is_refused(self):
        source_2026 = available_folder("w2", 2026)
        source_2027 = available_folder("w2", 2027)
        if source_2026 is None or source_2027 is None:
            self.skipTest("Both 2026 and 2027 official W-2 PDFs are needed for this check")
        bytes_2026 = (Path(source_2026) / irs_form_w2._find_form("w2", 2026, source_2026, offline).name).read_bytes()
        bytes_2027 = (Path(source_2027) / irs_form_w2._find_form("w2", 2027, source_2027, offline).name).read_bytes()

        def fetch_2026(url, target):
            target.write_bytes(bytes_2026)

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "out.pdf"
            # Ask for 2027 while only the 2026 bytes are served: must refuse, not fill.
            with self.assertRaises(W2FormError) as caught:
                irs_form_w2.fill_w2_pdf(row(), INFO, 2027, target, employee_fields=EMPLOYEE,
                                        folder=folder, fetch=fetch_2026)
            self.assertIn("2027 revision", str(caught.exception))
            self.assertFalse(target.exists())
            # A cached 2026 PDF under the generic name is used for 2026, not for 2027.
            (Path(folder) / "fw2.pdf").write_bytes(bytes_2026)

            def fetch_2027(url, target):
                target.write_bytes(bytes_2027)

            fields, _ = irs_form_w2.fields_w2(row(), INFO, 2027, EMPLOYEE, folder=folder,
                                              fetch=fetch_2027)
            self.assertTrue(fields)

    def test_unknown_field_name_refused(self):
        folder = available_folder("w2", 2026) or available_folder("w2", 2027)
        if folder is None:
            self.skipTest("No cached official Form W-2 PDF is available offline")
        year = 2026 if available_folder("w2", 2026) else 2027
        with tempfile.TemporaryDirectory() as out_dir:
            target = Path(out_dir) / "out.pdf"
            with self.assertRaises(W2FormError):
                irs_form_w2._fill("w2", year, {"not.a.field": "1"}, target, folder, offline)
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
