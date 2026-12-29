"""Bank-specific positive-pay profiles. Every bank and profile here is synthetic."""
import csv
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from aera.check_designer import default_check_layout
from aera.check_flow import CheckBook
from aera.checks import Check, CheckRegister
from aera.positive_pay import (
    PositivePayError, PositivePayField, PositivePayLibrary, PositivePayProfile,
    render, render_positive_pay, validate_register,
)

D = Decimal
ACCOUNT = "Checking"


def register():
    reg = CheckRegister(account=ACCOUNT, next_number=500)
    reg, _ = reg.issue("2026-12-01", "Synthetic Vendor", D("12.50"))
    reg, _ = reg.issue("2026-12-02", "Synthetic Vendor B", D("7.00"))
    reg = reg.void(501, "misprinted", "accountant")
    return reg


def field(source, **kw):
    return PositivePayField(source, **kw)


def delimited(**kw):
    values = dict(
        name="Synthetic Bank CSV", bank_name="Synthetic Bank", format="delimited",
        fields=(field("account"), field("check_number"), field("issue_date"), field("amount"),
                field("status"), field("payee", header="Payee Name")),
        delimiter="|", date_format="%Y%m%d", amount_places=2, amount_style="decimal",
        void_mode="status", include_voids=True, column_header=True,
        header_lines=("HDR|SYNTHETIC BANK POSITIVE PAY",),
        trailer_template="TRL|{row_count}|{issued_count}|{issued_total}|{void_count}|{void_total}",
        line_ending="\n",
    )
    values.update(kw)
    return PositivePayProfile(**values)


def fixed(**kw):
    values = dict(
        name="Synthetic Bank Fixed", bank_name="Synthetic Bank", format="fixed",
        fields=(field("check_number", width=6, align="right", pad="0"),
                field("amount", width=8, align="right", pad="0"),
                field("issue_date", width=8), field("status", width=1),
                field("payee", width=18)),
        date_format="%Y%m%d", amount_places=2, amount_style="implied", include_voids=True,
        issued_code="i", void_code="v",
        column_header=False, header_lines=("SYNTHETIC FIXED HEADER",),
        trailer_template="T{issued_count}{issued_total}", line_ending="\r\n",
    )
    values.update(kw)
    return PositivePayProfile(**values)


class DelimitedProfileTests(unittest.TestCase):
    def test_profile_renders_bank_layout_with_headers_and_control_trailer(self):
        text = render_positive_pay(register(), delimited())
        self.assertEqual(text.splitlines(), [
            "HDR|SYNTHETIC BANK POSITIVE PAY",
            "account|check_number|issue_date|amount|status|Payee Name",
            "Checking|500|20261201|12.50|issued|Synthetic Vendor",
            "Checking|501|20261202|7.00|void|Synthetic Vendor B",
            "TRL|2|1|12.50|1|7.00",
        ])
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(render(register(), delimited()), text)

    def test_delimited_values_are_quoted_when_they_contain_delimiter_or_quotes(self):
        reg = CheckRegister("Checking", 1)
        reg, _ = reg.issue("2026-12-01", 'Vendor "A" | Co', D("100.00"))
        profile = delimited(header_lines=(), trailer_template="", include_voids=False)
        lines = render_positive_pay(reg, profile).splitlines()
        rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter="|"))
        self.assertEqual(rows[1][5], 'Vendor "A" | Co')
        self.assertEqual(rows[1][0], "Checking")

    def test_void_mode_debit_credit_uses_codes_and_can_exclude_voids(self):
        profile = delimited(void_mode="debit_credit", header_lines=(), trailer_template="")
        lines = render_positive_pay(register(), profile).splitlines()
        self.assertIn("Checking|500|20261201|12.50|D|Synthetic Vendor", lines)
        self.assertIn("Checking|501|20261202|7.00|C|Synthetic Vendor B", lines)
        no_voids = delimited(include_voids=False, header_lines=(), trailer_template="")
        lines = render_positive_pay(register(), no_voids).splitlines()
        self.assertEqual(len(lines), 2)  # header + one issued row
        self.assertTrue(lines[1].endswith("|issued|Synthetic Vendor"))

    def test_crlf_line_ending_is_honored(self):
        text = render_positive_pay(register(), delimited(line_ending="\r\n", header_lines=(), trailer_template=""))
        self.assertIn("\r\n", text)
        self.assertNotIn("\n", text.replace("\r\n", ""))

    def test_profiles_without_column_header_start_with_raw_rows(self):
        text = render_positive_pay(register(), delimited(column_header=False, header_lines=(), trailer_template=""))
        self.assertTrue(text.startswith("Checking|500|"))


class FixedProfileTests(unittest.TestCase):
    def test_fixed_width_profile_pads_fields_and_respects_widths(self):
        text = render_positive_pay(register(), fixed())
        lines = text.split("\r\n")[:-1]
        self.assertEqual(lines[0], "SYNTHETIC FIXED HEADER")
        self.assertEqual(lines[1], "0005000000125020261201iSynthetic Vendor  ")
        self.assertEqual(len(lines[1]), 41)
        self.assertEqual(lines[2], "0005010000070020261202vSynthetic Vendor B")
        self.assertEqual(lines[3], "T11250")
        self.assertTrue(text.endswith("\r\n"))

    def test_fixed_header_must_fit_column_and_short_header_works(self):
        with self.assertRaisesRegex(PositivePayError, "Header"):
            fixed(column_header=True)
        profile = fixed(column_header=True, fields=(
            field("check_number", header="CHK", width=6), field("amount", header="AMT", width=8),
            field("issue_date", header="DATE", width=8), field("status", header="S", width=1),
            field("payee", header="PAYEE", width=18),
        ))
        lines = render_positive_pay(register(), profile).split("\r\n")
        self.assertEqual(lines[1], "CHK   AMT     DATE    SPAYEE             ")
        self.assertEqual(len(lines[1]), 41)

    def test_value_wider_than_fixed_column_is_refused_not_truncated(self):
        profile = fixed(include_voids=False, fields=(field("check_number", width=6), field("amount", width=8),
                                field("issue_date", width=8), field("payee", width=5)))
        with self.assertRaisesRegex(PositivePayError, "wider than its 5-character column"):
            render_positive_pay(register(), profile)

    def test_implied_amounts_and_zero_places(self):
        profile = fixed(amount_places=0, include_voids=False, fields=(field("check_number", width=6, align="right", pad="0"),
                                                field("amount", width=8, align="right", pad="0")))
        reg = CheckRegister("A", 1)
        reg, _ = reg.issue("2026-12-01", "V", D("12.50"))
        lines = render_positive_pay(reg, profile).split("\r\n")
        self.assertEqual(lines[1], "00000100000013")  # half-up rounding to whole dollars


class ProfileValidationTests(unittest.TestCase):
    def test_required_fields_and_duplicate_or_unknown_mappings_are_refused(self):
        with self.assertRaisesRegex(PositivePayError, "required field"):
            delimited(fields=(field("account"), field("status")))
        with self.assertRaisesRegex(PositivePayError, "twice"):
            delimited(fields=(field("check_number"), field("check_number"), field("amount")))
        with self.assertRaisesRegex(PositivePayError, "Unknown positive-pay field"):
            field("routing")

    def test_fixed_requires_widths_and_delimited_refuses_them(self):
        with self.assertRaisesRegex(PositivePayError, "needs a width"):
            fixed(fields=(field("check_number"), field("amount", width=8)))
        with self.assertRaisesRegex(PositivePayError, "must not set a fixed width"):
            delimited(fields=(field("check_number", width=6), field("amount")))

    def test_bad_delimiter_date_places_style_and_modes_are_refused(self):
        with self.assertRaisesRegex(PositivePayError, "Delimiter"):
            delimited(delimiter="||")
        with self.assertRaisesRegex(PositivePayError, "Delimiter"):
            delimited(delimiter='"')
        with self.assertRaisesRegex(PositivePayError, "Date format"):
            delimited(date_format="%d-%b-%Y")
        for bad in (-1, 7, True, 2.0):
            with self.subTest(places=bad), self.assertRaisesRegex(PositivePayError, "amount_places"):
                delimited(amount_places=bad)
        with self.assertRaisesRegex(PositivePayError, "amount_style"):
            delimited(amount_style="float")
        with self.assertRaisesRegex(PositivePayError, "void_mode"):
            delimited(void_mode="delete")
        with self.assertRaisesRegex(PositivePayError, "must differ"):
            delimited(issued_code="X", void_code="X")

    def test_void_rows_cannot_be_ambiguous(self):
        # Without a status field, a void row would look exactly like an issued row.
        fields = (field("check_number"), field("amount"))
        with self.assertRaisesRegex(PositivePayError, "status field"):
            delimited(fields=fields, include_voids=True)
        profile = delimited(fields=fields, include_voids=False, header_lines=(), trailer_template="")
        self.assertEqual(len(render_positive_pay(register(), profile).splitlines()), 2)

    def test_status_codes_must_fit_a_fixed_status_column(self):
        with self.assertRaisesRegex(PositivePayError, "Status codes"):
            fixed(issued_code="ISSUED", fields=(field("check_number", width=6), field("amount", width=8),
                                               field("status", width=1)))
        with self.assertRaisesRegex(PositivePayError, "delimiter"):
            delimited(issued_code="I|X", header_lines=(), trailer_template="")

    def test_header_and_trailer_validation(self):
        with self.assertRaisesRegex(PositivePayError, "one line"):
            delimited(header_lines=("a\nb",))
        with self.assertRaisesRegex(PositivePayError, "unknown value"):
            delimited(trailer_template="T|{mystery}")
        with self.assertRaisesRegex(PositivePayError, "format specs"):
            delimited(trailer_template="T|{row_count:03d}")
        with self.assertRaisesRegex(PositivePayError, "not valid"):
            delimited(trailer_template="T|{row_count")
        with self.assertRaisesRegex(PositivePayError, "line_ending"):
            delimited(line_ending="\r")

    def test_register_and_profile_types_are_checked(self):
        with self.assertRaisesRegex(PositivePayError, "PositivePayProfile"):
            validate_register(register(), {})
        with self.assertRaisesRegex(PositivePayError, "CheckRegister"):
            validate_register({}, delimited())
        bad = CheckRegister("A", 2, (Check(1, "not-a-date", "V", D("1.00")),))
        with self.assertRaisesRegex(PositivePayError, "YYYY-MM-DD"):
            validate_register(bad, delimited())
        float_check = CheckRegister("A", 2, (Check(1, "2026-01-01", "V", 1.5),))
        with self.assertRaisesRegex(PositivePayError, "positive exact Decimal"):
            validate_register(float_check, delimited())

    def test_validate_register_reports_counts_without_rendering(self):
        summary = validate_register(register(), delimited())
        self.assertEqual(summary, {"row_count": 2, "issued_count": 1, "void_count": 1,
                                   "issued_total": D("12.50"), "void_total": D("7.00"),
                                   "included_checks": 2})


class ProfilePersistenceTests(unittest.TestCase):
    def test_profile_json_round_trip_is_deterministic(self):
        profile = fixed()
        first = profile.to_json()
        restored = PositivePayProfile.from_json(first)
        self.assertEqual(restored, profile)
        self.assertEqual(restored.to_json(), first)
        self.assertEqual(restored.issued_code, "i")

    def test_profile_reader_is_strict(self):
        data = delimited().to_dict()
        data["extra"] = 1
        with self.assertRaisesRegex(PositivePayError, "unknown keys"):
            PositivePayProfile.from_dict(data)
        data = delimited().to_dict()
        del data["fields"]
        with self.assertRaisesRegex(PositivePayError, "missing"):
            PositivePayProfile.from_dict(data)
        data = delimited().to_dict()
        data["schema"] = "other/1"
        with self.assertRaisesRegex(PositivePayError, "schema"):
            PositivePayProfile.from_dict(data)
        with self.assertRaisesRegex(PositivePayError, "JSON"):
            PositivePayProfile.from_json("not json")

    def test_library_saves_loads_replaces_and_removes_profiles(self):
        library = PositivePayLibrary().add(delimited())
        library = library.add(fixed())
        self.assertEqual(library.names(), ("Synthetic Bank CSV", "Synthetic Bank Fixed"))
        self.assertEqual(PositivePayLibrary.from_json(library.to_json()), library)
        with self.assertRaisesRegex(PositivePayError, "already exists"):
            library.add(delimited())
        replaced = library.add(delimited(delimiter=","), replace=True)
        self.assertEqual(replaced.get("Synthetic Bank CSV").delimiter, ",")
        self.assertEqual(library.remove("Synthetic Bank Fixed").names(), ("Synthetic Bank CSV",))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profiles" / "positive-pay.json"
            library.save(path)
            self.assertEqual(PositivePayLibrary.load(path), library)
            self.assertFalse(list(path.parent.glob("*.partial")))
            self.assertEqual(library.to_json(), library.to_json())

    def test_library_refuses_duplicate_names_and_bad_schema(self):
        library = PositivePayLibrary().add(delimited())
        import json
        data = json.loads(library.to_json())
        data["profiles"].append(data["profiles"][0])
        with self.assertRaisesRegex(PositivePayError, "unique"):
            PositivePayLibrary.from_dict(data)
        with self.assertRaisesRegex(PositivePayError, "exactly"):
            PositivePayLibrary.from_dict({"schema": "aera-positive-pay-library/1"})
        with self.assertRaisesRegex(PositivePayError, "schema"):
            PositivePayLibrary.from_dict({"schema": "v2", "profiles": []})


class CheckBookPositivePayTests(unittest.TestCase):
    def test_check_book_exports_using_a_profile_and_writes_file_atomically(self):
        book = CheckBook.open_designer("Checking", 500, default_check_layout())
        from aera.check_flow import CheckDraft
        book = book.print_check(CheckDraft("DR-1", "Synthetic Vendor", D("12.50"), "2026-12-01", "m",
                                           (("6000", "x", D("12.50")),)))
        book = book.void_check(500, "accountant", "misprinted", "a.user")
        self.assertEqual(book.render_positive_pay(delimited()), render_positive_pay(book.register, delimited()))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "positive-pay.txt"
            saved = book.export_positive_pay(delimited(), path)
            self.assertEqual(saved, path)
            self.assertEqual(path.read_text(encoding="utf-8"), book.render_positive_pay(delimited()))
            self.assertEqual(path.read_bytes(), book.render_positive_pay(delimited()).encode("utf-8"))
            self.assertFalse(list(Path(folder).glob("*.partial")))


if __name__ == "__main__":
    unittest.main()
