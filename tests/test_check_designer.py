"""Backend check/voucher designer tests. Synthetic data only; no physical printer is claimed."""
import io
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from aera.check_designer import (
    CheckDesignerError, CheckDesignerLayout, DesignerField, LayoutLibrary, PAGE_PRESETS,
    amount_in_words, default_check_layout, default_fields, preview_pdf, render_pdf,
)
from aera.check_flow import CheckBook, CheckDraft
from aera.checks import CheckLayout, LayoutField

D = Decimal
ACCOUNT = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def sample_layout(**changes):
    base = default_check_layout()
    fields = {
        "name": base.name, "fields": base.fields, "page_width_mm": base.page_width_mm,
        "page_height_mm": base.page_height_mm, "page_preset": base.page_preset,
        "offset_x_mm": base.offset_x_mm, "offset_y_mm": base.offset_y_mm,
    }
    fields.update(changes)
    return CheckDesignerLayout(**fields)


def draft():
    return CheckDraft("DR-1", "Synthetic Vendor", D("125.50"), "2026-12-17", "Invoice 77",
                      (("6000 Supplies", "paper", D("100.00")), ("6010 Freight", "shipping", D("25.50"))))


class DesignerModelTests(unittest.TestCase):
    def test_default_layout_is_valid_and_has_required_fields(self):
        layout = default_check_layout()
        self.assertEqual(layout.page_preset, "check_letter")
        self.assertEqual([f.name for f in layout.fields],
                         ["date", "payee", "amount", "words", "memo", "stub"])
        self.assertTrue(layout.to_check_layout().field("payee"))

    def test_required_field_cannot_be_missing_or_removed(self):
        without_memo = tuple(f for f in default_fields() if f.name != "memo")
        with self.assertRaisesRegex(CheckDesignerError, "memo"):
            sample_layout(fields=without_memo)
        with self.assertRaisesRegex(CheckDesignerError, "memo"):
            default_check_layout().without_field("memo")

    def test_duplicate_names_and_bad_field_geometry_are_refused(self):
        field = DesignerField("payee", D("1"), D("1"), D("10"), D("5"))
        with self.assertRaisesRegex(CheckDesignerError, "unique"):
            sample_layout(fields=default_fields() + (field,))
        with self.assertRaises(CheckDesignerError):
            DesignerField("x", D("1"), D("1"), D("0"), D("5"))
        with self.assertRaises(CheckDesignerError):
            DesignerField("x", D("1"), D("-1"), D("10"), D("5"))
        with self.assertRaisesRegex(CheckDesignerError, "font size"):
            DesignerField("x", D("1"), D("1"), D("10"), D("5"), font_size=7)
        with self.assertRaisesRegex(CheckDesignerError, "align"):
            DesignerField("x", D("1"), D("1"), D("10"), D("5"), align="justify")

    def test_fields_can_be_moved_added_and_removed_by_returning_new_layouts(self):
        base = default_check_layout()
        moved = base.move_field("payee", "30", "40")
        self.assertEqual((moved.field("payee").x_mm, moved.field("payee").y_mm), (D("30"), D("40")))
        self.assertEqual(base.field("payee").y_mm, D("22"))
        added = moved.with_field(DesignerField("check_number", D("10"), D("5"), D("30"), D("6")))
        self.assertEqual(added.field("check_number").label, "check_number")
        self.assertEqual([f.name for f in added.without_field("check_number").fields],
                         [f.name for f in moved.fields])

    def test_page_presets_are_enforced_and_custom_sizes_are_allowed(self):
        for preset, (width, height) in PAGE_PRESETS.items():
            layout = sample_layout(fields=default_fields(), page_preset=preset,
                                   page_width_mm=width, page_height_mm=height)
            self.assertEqual(layout.page_preset, preset)
        with self.assertRaisesRegex(CheckDesignerError, "Page preset"):
            sample_layout(fields=default_fields(), page_preset="letter",
                          page_width_mm=D("210"), page_height_mm=D("297"))
        custom = sample_layout(fields=default_fields(), page_preset="custom",
                               page_width_mm=D("200"), page_height_mm=D("100"))
        self.assertEqual(custom.page_preset, "custom")
        with self.assertRaisesRegex(CheckDesignerError, "Unknown page preset"):
            sample_layout(fields=default_fields(), page_preset="postcard")

    def test_printer_offsets_move_all_fields_and_refuse_off_page_boxes(self):
        layout = default_check_layout().with_offset("2.5", "-1.5")
        self.assertEqual((layout.offset_x_mm, layout.offset_y_mm), (D("2.5"), D("-1.5")))
        with self.assertRaisesRegex(CheckDesignerError, "off the page"):
            layout.with_offset("40", "0")
        with self.assertRaisesRegex(CheckDesignerError, "off the page"):
            sample_layout(fields=default_fields(), offset_y_mm=D("-6"))
        with self.assertRaisesRegex(CheckDesignerError, "between"):
            layout.with_offset("51", "0")
        with self.assertRaisesRegex(CheckDesignerError, "millimetres"):
            layout.with_offset("two", "0")

    def test_float_coordinates_are_refused(self):
        with self.assertRaisesRegex(CheckDesignerError, "exact decimal"):
            DesignerField("x", 1.5, D("1"), D("10"), D("5"))
        data = default_check_layout().to_dict()
        data["offset_x_mm"] = 0.5
        with self.assertRaisesRegex(CheckDesignerError, "exact decimal"):
            CheckDesignerLayout.from_dict(data)

    def test_conversion_to_existing_check_layout_round_trips(self):
        designer = default_check_layout().with_offset("3", "4")
        compact = designer.to_check_layout()
        self.assertIsInstance(compact, CheckLayout)
        restored = CheckDesignerLayout.from_check_layout(compact, name="Restored")
        self.assertEqual([(f.name, f.x_mm, f.y_mm, f.width_mm, f.height_mm) for f in restored.fields],
                         [(f.name, f.x_mm, f.y_mm, f.width_mm, f.height_mm) for f in designer.fields])
        self.assertEqual(restored.page_preset, "check_letter")
        self.assertEqual((restored.offset_x_mm, restored.offset_y_mm), (D("0"), D("0")))

    def test_from_check_layout_accepts_a_custom_size(self):
        compact = CheckLayout(D("200"), D("100"), (
            LayoutField("date", D("10"), D("10"), D("30"), D("6")),
            LayoutField("payee", D("10"), D("20"), D("80"), D("8")),
            LayoutField("amount", D("110"), D("20"), D("40"), D("8")),
            LayoutField("memo", D("10"), D("40"), D("80"), D("8")),
        ))
        designer = CheckDesignerLayout.from_check_layout(compact)
        self.assertEqual(designer.page_preset, "custom")
        self.assertEqual((designer.page_width_mm, designer.page_height_mm), (D("200"), D("100")))


class DesignerPersistenceTests(unittest.TestCase):
    def test_json_round_trip_is_deterministic_and_exact(self):
        layout = default_check_layout().with_offset("-0.5", "1.25")
        first = layout.to_json()
        second = CheckDesignerLayout.from_json(first).to_json()
        self.assertEqual(first, second)
        restored = CheckDesignerLayout.from_json(first)
        self.assertEqual(restored, layout)
        self.assertEqual(restored.fields[0].x_mm, D("160"))
        json.loads(first)

    def test_strict_reader_refuses_unknown_missing_or_bad_schema(self):
        data = default_check_layout().to_dict()
        data["extra"] = 1
        with self.assertRaisesRegex(CheckDesignerError, "unknown keys"):
            CheckDesignerLayout.from_dict(data)
        data = default_check_layout().to_dict()
        del data["fields"]
        with self.assertRaisesRegex(CheckDesignerError, "missing"):
            CheckDesignerLayout.from_dict(data)
        data = default_check_layout().to_dict()
        data["schema"] = "other/1"
        with self.assertRaisesRegex(CheckDesignerError, "schema"):
            CheckDesignerLayout.from_dict(data)
        with self.assertRaisesRegex(CheckDesignerError, "JSON"):
            CheckDesignerLayout.from_json("{not json")

    def test_layout_saves_and_loads_atomically(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nested" / "layout.json"
            layout = default_check_layout().with_name("Office check stock").with_offset("1", "2")
            saved = layout.save(path)
            self.assertEqual(saved, path)
            self.assertEqual(CheckDesignerLayout.load(path), layout)
            self.assertFalse(list(path.parent.glob("*.partial")))
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(CheckDesignerError):
                CheckDesignerLayout.load(path)

    def test_library_round_trip_replace_remove_and_duplicate_rules(self):
        library = LayoutLibrary().add(default_check_layout())
        second = default_check_layout().with_name("Three-per-page").with_offset("0", "0")
        second = second.move_field("payee", "25", "24")
        library = library.add(second)
        self.assertEqual(library.names(), ("Standard check", "Three-per-page"))
        self.assertEqual(LayoutLibrary.from_json(library.to_json()), library)
        with self.assertRaisesRegex(CheckDesignerError, "already exists"):
            library.add(second)
        replaced = library.add(second.with_offset("1", "1"), replace=True)
        self.assertEqual(replaced.get("Three-per-page").offset_x_mm, D("1"))
        self.assertEqual(library.remove("Three-per-page").names(), ("Standard check",))
        with self.assertRaisesRegex(CheckDesignerError, "no saved layout"):
            library.remove("missing")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "layouts.json"
            library.save(path)
            self.assertEqual(LayoutLibrary.load(path), library)
            self.assertEqual(library.to_json(), library.to_json())

    def test_library_reader_refuses_duplicate_names_and_bad_keys(self):
        data = json.loads(LayoutLibrary().add(default_check_layout()).to_json())
        data["layouts"].append(data["layouts"][0])
        with self.assertRaisesRegex(CheckDesignerError, "unique"):
            LayoutLibrary.from_dict(data)
        with self.assertRaisesRegex(CheckDesignerError, "exactly"):
            LayoutLibrary.from_dict({"schema": "aera-check-layout-library/1"})


class DesignerRenderTests(unittest.TestCase):
    def test_amount_in_words_is_exact(self):
        self.assertEqual(amount_in_words(D("0.05")), "Zero and 05/100")
        self.assertEqual(amount_in_words(D("1234.56")), "One thousand two hundred thirty-four and 56/100")

    def test_preview_test_page_is_a_pdf_with_boxes_grid_and_sample_values(self):
        from pypdf import PdfReader
        pdf = preview_pdf(default_check_layout())
        self.assertTrue(pdf.startswith(b"%PDF-"))
        reader = PdfReader(io.BytesIO(pdf))
        self.assertEqual(len(reader.pages), 1)
        text = reader.pages[0].extract_text()
        for needle in ("NOT A CHECK", "test page", "Sample Payee Name", "Payee", "Date"):
            self.assertIn(needle, text)
        # Page size is the check-stock preset in points: 215.9 x 88.9 mm.
        box = reader.pages[0].mediabox
        self.assertAlmostEqual(float(box.width), 215.9 * 72 / 25.4, places=1)
        self.assertAlmostEqual(float(box.height), 88.9 * 72 / 25.4, places=1)

    def test_render_refuses_missing_required_data_and_too_wide_or_tall_text(self):
        with self.assertRaisesRegex(CheckDesignerError, "payee"):
            render_pdf(default_check_layout(), {"date": "2026-01-31", "amount": D("1.00"), "memo": "m"})
        tiny_payee = sample_layout(fields=tuple(
            DesignerField("payee", D("20"), D("22"), D("5"), D("8"), "Payee") if f.name == "payee" else f
            for f in default_fields()))
        with self.assertRaisesRegex(CheckDesignerError, "too wide"):
            render_pdf(tiny_payee, {"date": "2026-01-31", "payee": "Long Synthetic Payee",
                                    "amount": D("1.00"), "memo": "m"})
        tiny_stub = sample_layout(fields=tuple(
            DesignerField("stub", D("20"), D("58"), D("180"), D("4"), "Stub") if f.name == "stub" else f
            for f in default_fields()))
        with self.assertRaisesRegex(CheckDesignerError, "points high"):
            render_pdf(tiny_stub, {"date": "2026-01-31", "payee": "Synthetic", "amount": D("1.00"),
                                   "memo": "m", "voucher_lines": [("A", "one", D("0.50")), ("B", "two", D("0.50"))]})

    def test_render_offset_override_changes_output_and_off_page_override_is_refused(self):
        layout = default_check_layout()
        values = {"check_number": 1001, "date": "2026-01-31", "payee": "Synthetic",
                  "amount": D("10.00"), "memo": "m"}
        normal = render_pdf(layout, values)
        shifted = render_pdf(layout, values, offset_x_mm="2", offset_y_mm="1")
        self.assertNotEqual(normal, shifted)
        with self.assertRaisesRegex(CheckDesignerError, "off the page"):
            render_pdf(layout, values, offset_x_mm="40")
        self.assertEqual(layout.offset_x_mm, D("0"))  # an override changes nothing saved

    def test_rendered_check_pdf_contains_the_voucher_text_and_amount_words(self):
        from pypdf import PdfReader
        values = {"check_number": 1001, "date": "2026-01-31", "payee": "Synthetic Payee",
                  "amount": D("1234.56"), "memo": "Invoice 8",
                  "voucher_lines": [("Expense account", "sample", D("1234.56"))]}
        pdf = render_pdf(default_check_layout(), values)
        text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        for needle in ("Synthetic Payee", "**1,234.56**", "One thousand two hundred thirty-four and 56/100",
                       "Invoice 8", "Check 1001"):
            self.assertIn(needle, text)


class DesignerFlowTests(unittest.TestCase):
    def test_check_book_opens_and_renders_from_a_designer_layout(self):
        designer = default_check_layout().with_offset("1", "1")
        book = CheckBook.open_designer(ACCOUNT, 1001, designer).print_check(draft())
        pdf = book.render_check_pdf()
        self.assertTrue(pdf.startswith(b"%PDF-"))
        from pypdf import PdfReader
        text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        self.assertIn("Synthetic Vendor", text)
        self.assertIn("Check 1001", text)
        # Test page renders without changing the register.
        sample = book.sample_pdf()
        self.assertTrue(sample.startswith(b"%PDF-"))
        self.assertNotEqual(pdf, sample)
        self.assertEqual(book.register.next_number, 1002)

    def test_voucher_lookup_by_number_and_missing_voucher_refusal(self):
        empty = CheckBook.open_designer(ACCOUNT, 1001, default_check_layout())
        with self.assertRaisesRegex(Exception, "no printed check voucher"):
            empty.render_check_pdf()
        book = empty.print_check(draft()).print_check(CheckDraft(
            "DR-2", "Second Vendor", D("2.00"), "2026-12-18", "", (("6000", "x", D("2.00")),)))
        self.assertTrue(book.render_check_pdf(1001).startswith(b"%PDF-"))
        with self.assertRaisesRegex(Exception, "no printed voucher"):
            book.render_check_pdf(9999)

    def test_check_book_conversion_keeps_register_vouchers_and_access_log(self):
        book = CheckBook.open_designer(ACCOUNT, 1001, default_check_layout()).print_check(draft())
        book = book.void_check(1001, "accountant", "misprinted", "a.user")
        moved = book.designer_layout().move_field("payee", "25", "24")
        updated = book.with_designer_layout(moved)
        self.assertEqual(updated.register, book.register)
        self.assertEqual(updated.vouchers, book.vouchers)
        self.assertEqual(updated.access_log, book.access_log)
        self.assertEqual(updated.layout.field("payee").x, D("25"))


if __name__ == "__main__":
    unittest.main()
