"""Persisted check/voucher layout designer with printer calibration offsets.

This module is the domain model behind a check designer.  Coordinates are millimetres from
the page's top-left corner.  A layout carries two printer calibration offsets (right and
down).  Nothing here claims that a physical printer is aligned: printing a test page and
adjusting the offsets is the calibration step.

The existing :class:`aera.checks.CheckLayout` remains the compact print-time model.  A
:class:`CheckDesignerLayout` converts to it and back, and also renders a check or a test
page as a PDF (ReportLab is imported lazily).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
import io
import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from aera.checks import CheckError, CheckLayout, LayoutField


class CheckDesignerError(CheckError):
    """Refused check designer layout, save file or render request."""


# Page presets in millimetres: (width, height).
PAGE_PRESETS = {
    "letter": (Decimal("215.9"), Decimal("279.4")),
    "a4": (Decimal("210"), Decimal("297")),
    "check_letter": (Decimal("215.9"), Decimal("88.9")),
    "check_a4": (Decimal("210"), Decimal("99")),
}
REQUIRED_LAYOUT_FIELDS = ("date", "payee", "amount", "memo")
KNOWN_FIELDS = ("date", "payee", "amount", "words", "memo", "stub", "check_number")
ALIGNMENTS = ("left", "center", "right")
MIN_FONT_SIZE = 8
MAX_FONT_SIZE = 14
MAX_OFFSET_MM = Decimal("50")
LAYOUT_SCHEMA = "aera-check-layout/1"
LIBRARY_SCHEMA = "aera-check-layout-library/1"
_FIELD_KEYS = {"name", "label", "x_mm", "y_mm", "width_mm", "height_mm", "font_size", "align"}
_LAYOUT_KEYS = {"schema", "name", "page_preset", "page_width_mm", "page_height_mm",
                "offset_x_mm", "offset_y_mm", "fields"}
_LIBRARY_KEYS = {"schema", "layouts"}


def _number(value: Any, label: str, *, allow_negative: bool = False) -> Decimal:
    """Exact Decimal from a string/int/Decimal. Floats and bools are refused."""
    if isinstance(value, bool) or isinstance(value, float):
        raise CheckDesignerError(f"{label} must be an exact decimal value, not {value!r}.")
    if not isinstance(value, (str, int, Decimal)):
        raise CheckDesignerError(f"{label} must be a number in millimetres.")
    text = str(value).strip()
    if not text:
        raise CheckDesignerError(f"{label} is required.")
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise CheckDesignerError(f"{label} must be a number in millimetres, not {value!r}.") from None
    if not number.is_finite():
        raise CheckDesignerError(f"{label} must be a finite number.")
    if not allow_negative and number < 0:
        raise CheckDesignerError(f"{label} cannot be negative.")
    return number


def _text(value: Any, label: str, limit: int = 200) -> str:
    if not isinstance(value, str):
        raise CheckDesignerError(f"{label} must be text.")
    clean = value.strip()
    if not clean:
        raise CheckDesignerError(f"{label} is required.")
    if len(clean) > limit:
        raise CheckDesignerError(f"{label} has more than {limit} characters.")
    if "\n" in clean or "\r" in clean:
        raise CheckDesignerError(f"{label} must be one line.")
    return clean


def amount_in_words(amount: Decimal) -> str:
    """Exact dollar amount in words, e.g. Decimal('12.05') -> 'Twelve and 05/100'."""
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
        raise CheckDesignerError("amount must be a nonnegative finite Decimal")
    cents = int((amount * 100).to_integral_value())
    ones = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
            "fifteen sixteen seventeen eighteen nineteen").split()
    tens = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")

    def words(n: int) -> str:
        if n < 20:
            return ones[n]
        if n < 100:
            return tens[n // 10] + ("-" + ones[n % 10] if n % 10 else "")
        if n < 1000:
            return ones[n // 100] + " hundred" + (" " + words(n % 100) if n % 100 else "")
        for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")):
            if n >= size:
                return f"{words(n // size)} {name}" + (" " + words(n % size) if n % size else "")
        raise AssertionError("unreachable")

    text = f"{words(cents // 100)} and {cents % 100:02d}/100"
    return text[0].upper() + text[1:]


@dataclass(frozen=True)
class DesignerField:
    """One editable box on a check or voucher, in millimetres from the page's top-left."""
    name: str
    x_mm: Decimal
    y_mm: Decimal
    width_mm: Decimal
    height_mm: Decimal
    label: str = ""
    font_size: int = 11
    align: str = "left"

    def __post_init__(self):
        object.__setattr__(self, "name", _text(self.name, "Field name", 60))
        object.__setattr__(self, "label", _text(self.label or self.name, "Field label", 80))
        for attr in ("x_mm", "y_mm", "width_mm", "height_mm"):
            object.__setattr__(self, attr, _number(getattr(self, attr), f"{self.name} {attr}"))
        if self.width_mm <= 0 or self.height_mm <= 0:
            raise CheckDesignerError(f"Field {self.name!r} needs a width and height above zero.")
        if isinstance(self.font_size, bool) or not isinstance(self.font_size, int) or \
                not MIN_FONT_SIZE <= self.font_size <= MAX_FONT_SIZE:
            raise CheckDesignerError(
                f"Field {self.name!r} font size must be a whole number from {MIN_FONT_SIZE} to {MAX_FONT_SIZE}.")
        if self.align not in ALIGNMENTS:
            raise CheckDesignerError(f"Field {self.name!r} align must be left, center or right.")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name, "label": self.label,
            "x_mm": str(self.x_mm), "y_mm": str(self.y_mm),
            "width_mm": str(self.width_mm), "height_mm": str(self.height_mm),
            "font_size": self.font_size, "align": self.align,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DesignerField":
        if not isinstance(data, Mapping):
            raise CheckDesignerError("Each layout field must be an object.")
        missing = _FIELD_KEYS - set(data)
        extra = set(data) - _FIELD_KEYS
        if missing:
            raise CheckDesignerError(f"Layout field is missing: {', '.join(sorted(missing))}.")
        if extra:
            raise CheckDesignerError(f"Layout field has unknown keys: {', '.join(sorted(extra))}.")
        size = data["font_size"]
        if isinstance(size, bool) or not isinstance(size, int):
            raise CheckDesignerError("Font size must be a whole number from 8 to 14.")
        return cls(data["name"], _number(data["x_mm"], "x_mm"), _number(data["y_mm"], "y_mm"),
                   _number(data["width_mm"], "width_mm"), _number(data["height_mm"], "height_mm"),
                   data["label"], size, data["align"])


def default_fields() -> Tuple[DesignerField, ...]:
    """A compact letter check-stock layout matching the classic Aera check page."""
    return (
        DesignerField("date", Decimal("160"), Decimal("5"), Decimal("40"), Decimal("6"), "Date"),
        DesignerField("payee", Decimal("20"), Decimal("22"), Decimal("120"), Decimal("8"), "Payee"),
        DesignerField("amount", Decimal("155"), Decimal("22"), Decimal("45"), Decimal("8"),
                      "Amount in figures", align="right"),
        DesignerField("words", Decimal("20"), Decimal("34"), Decimal("180"), Decimal("7"), "Amount in words"),
        DesignerField("memo", Decimal("20"), Decimal("44"), Decimal("120"), Decimal("7"), "Memo"),
        DesignerField("stub", Decimal("20"), Decimal("58"), Decimal("180"), Decimal("26"), "Voucher stub"),
    )


def page_preset_for(width: Decimal, height: Decimal) -> str:
    for name, (preset_width, preset_height) in PAGE_PRESETS.items():
        if (width, height) == (preset_width, preset_height):
            return name
    return "custom"


@dataclass(frozen=True)
class CheckDesignerLayout:
    """A named, validated check/voucher layout with calibration offsets.

    ``fields`` are in layout coordinates.  ``offset_x_mm`` and ``offset_y_mm`` shift every
    printed item right and down without changing the saved field positions.  The shifted
    boxes must stay on the page.
    """
    name: str
    fields: Tuple[DesignerField, ...]
    page_width_mm: Decimal = Decimal("215.9")
    page_height_mm: Decimal = Decimal("88.9")
    page_preset: str = ""
    offset_x_mm: Decimal = Decimal("0")
    offset_y_mm: Decimal = Decimal("0")
    required_fields: Tuple[str, ...] = REQUIRED_LAYOUT_FIELDS

    def __post_init__(self):
        object.__setattr__(self, "name", _text(self.name, "Layout name", 100))
        object.__setattr__(self, "page_width_mm", _number(self.page_width_mm, "Page width"))
        object.__setattr__(self, "page_height_mm", _number(self.page_height_mm, "Page height"))
        if self.page_width_mm <= 0 or self.page_height_mm <= 0:
            raise CheckDesignerError("Page width and height must be above zero.")
        if self.page_width_mm > Decimal("2000") or self.page_height_mm > Decimal("2000"):
            raise CheckDesignerError("Page width and height must be 2000 mm or less.")
        preset = self.page_preset or page_preset_for(self.page_width_mm, self.page_height_mm)
        if preset != "custom" and preset not in PAGE_PRESETS:
            raise CheckDesignerError(f"Unknown page preset {preset!r}.")
        if preset != "custom":
            expected = PAGE_PRESETS[preset]
            if (self.page_width_mm, self.page_height_mm) != expected:
                raise CheckDesignerError(
                    f"Page preset {preset!r} is {expected[0]} x {expected[1]} mm, "
                    f"not {self.page_width_mm} x {self.page_height_mm} mm.")
        object.__setattr__(self, "page_preset", preset)
        fields = tuple(self.fields)
        if not fields or not all(isinstance(f, DesignerField) for f in fields):
            raise CheckDesignerError("A layout needs at least one DesignerField.")
        names = [f.name for f in fields]
        if len(names) != len(set(names)):
            raise CheckDesignerError("Layout field names must be unique.")
        missing = [name for name in self.required_fields if name not in names]
        if missing:
            raise CheckDesignerError(f"Layout is missing required fields: {', '.join(missing)}.")
        object.__setattr__(self, "fields", fields)
        for attr in ("offset_x_mm", "offset_y_mm"):
            number = _number(getattr(self, attr), attr.replace("_mm", " offset in mm"), allow_negative=True)
            if abs(number) > MAX_OFFSET_MM:
                raise CheckDesignerError(f"Printer offset must be between -{MAX_OFFSET_MM} and {MAX_OFFSET_MM} mm.")
            object.__setattr__(self, attr, number)
        self._check_bounds(self.offset_x_mm, self.offset_y_mm)

    def _check_bounds(self, offset_x: Decimal, offset_y: Decimal):
        for field in self.fields:
            left = field.x_mm + offset_x
            top = field.y_mm + offset_y
            if left < 0 or top < 0 or left + field.width_mm > self.page_width_mm or \
                    top + field.height_mm > self.page_height_mm:
                raise CheckDesignerError(
                    f"Field {field.name!r} is off the page at offset ({offset_x}, {offset_y}) mm.")

    def field(self, name: str) -> DesignerField:
        for field in self.fields:
            if field.name == name:
                return field
        raise CheckDesignerError(f"No layout field {name!r}.")

    def with_field(self, field: DesignerField) -> "CheckDesignerLayout":
        if not isinstance(field, DesignerField):
            raise CheckDesignerError("A DesignerField is required.")
        if any(f.name == field.name for f in self.fields):
            fields = tuple(field if f.name == field.name else f for f in self.fields)
        else:
            fields = self.fields + (field,)
        return replace(self, fields=fields)

    def without_field(self, name: str) -> "CheckDesignerLayout":
        if name in self.required_fields:
            raise CheckDesignerError(f"Required field {name!r} cannot be removed.")
        if not any(f.name == name for f in self.fields):
            raise CheckDesignerError(f"No layout field {name!r}.")
        return replace(self, fields=tuple(f for f in self.fields if f.name != name))

    def move_field(self, name: str, x_mm: Any, y_mm: Any) -> "CheckDesignerLayout":
        field = self.field(name)
        return self.with_field(replace(field, x_mm=_number(x_mm, f"{name} x"), y_mm=_number(y_mm, f"{name} y")))

    def with_offset(self, offset_x_mm: Any, offset_y_mm: Any) -> "CheckDesignerLayout":
        return replace(self, offset_x_mm=_number(offset_x_mm, "Printer X offset", allow_negative=True),
                       offset_y_mm=_number(offset_y_mm, "Printer Y offset", allow_negative=True))

    def with_name(self, name: str) -> "CheckDesignerLayout":
        return replace(self, name=name)

    def to_check_layout(self) -> CheckLayout:
        """The existing compact print-time layout (offsets are applied by the renderer)."""
        return CheckLayout(
            self.page_width_mm, self.page_height_mm,
            tuple(LayoutField(f.name, f.x_mm, f.y_mm, f.width_mm, f.height_mm) for f in self.fields),
        )

    @classmethod
    def from_check_layout(cls, layout: CheckLayout, *, name: str = "Standard check",
                          offsets: Tuple[Any, Any] = (0, 0)) -> "CheckDesignerLayout":
        if not isinstance(layout, CheckLayout):
            raise CheckDesignerError("A CheckLayout is required.")
        labels = {name: name.replace("_", " ").title() for name in KNOWN_FIELDS}
        fields = tuple(
            DesignerField(f.name, f.x, f.y, f.width, f.height, labels.get(f.name, f.name))
            for f in layout.fields
        )
        return cls(name, fields, layout.page_width, layout.page_height,
                   page_preset_for(layout.page_width, layout.page_height),
                   _number(offsets[0], "Printer X offset", allow_negative=True),
                   _number(offsets[1], "Printer Y offset", allow_negative=True))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": LAYOUT_SCHEMA,
            "name": self.name,
            "page_preset": self.page_preset,
            "page_width_mm": str(self.page_width_mm),
            "page_height_mm": str(self.page_height_mm),
            "offset_x_mm": str(self.offset_x_mm),
            "offset_y_mm": str(self.offset_y_mm),
            "fields": [f.to_dict() for f in self.fields],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2) + "\n"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CheckDesignerLayout":
        if not isinstance(data, Mapping):
            raise CheckDesignerError("A layout save must be an object.")
        missing = _LAYOUT_KEYS - set(data)
        extra = set(data) - _LAYOUT_KEYS
        if missing:
            raise CheckDesignerError(f"Layout save is missing: {', '.join(sorted(missing))}.")
        if extra:
            raise CheckDesignerError(f"Layout save has unknown keys: {', '.join(sorted(extra))}.")
        if data["schema"] != LAYOUT_SCHEMA:
            raise CheckDesignerError(f"Unsupported layout schema {data['schema']!r}.")
        raw_fields = data["fields"]
        if not isinstance(raw_fields, list):
            raise CheckDesignerError("Layout fields must be a list.")
        fields = tuple(DesignerField.from_dict(item) for item in raw_fields)
        preset = data["page_preset"]
        return cls(data["name"], fields, _number(data["page_width_mm"], "Page width"),
                   _number(data["page_height_mm"], "Page height"), preset,
                   _number(data["offset_x_mm"], "Printer X offset", allow_negative=True),
                   _number(data["offset_y_mm"], "Printer Y offset", allow_negative=True))

    @classmethod
    def from_json(cls, text: str) -> "CheckDesignerLayout":
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as error:
            raise CheckDesignerError(f"Layout file is not valid JSON: {error}") from None
        return cls.from_dict(data)

    def save(self, path: Any) -> Path:
        """Atomically write this layout as JSON; a failed save leaves no partial file."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".{target.name}.{os.getpid()}.partial")
        try:
            staged.write_text(self.to_json(), encoding="utf-8")
            os.replace(staged, target)
        finally:
            if staged.exists():
                staged.unlink()
        return target

    @classmethod
    def load(cls, path: Any) -> "CheckDesignerLayout":
        file = Path(path)
        try:
            return cls.from_json(file.read_text(encoding="utf-8"))
        except OSError as error:
            raise CheckDesignerError(f"Layout file cannot be read: {error}") from None


def default_check_layout() -> CheckDesignerLayout:
    return CheckDesignerLayout("Standard check", default_fields())


@dataclass(frozen=True)
class LayoutLibrary:
    """Named designer layouts saved together as one deterministic JSON document."""
    layouts: Tuple[CheckDesignerLayout, ...] = ()

    def __post_init__(self):
        layouts = tuple(self.layouts)
        if not all(isinstance(layout, CheckDesignerLayout) for layout in layouts):
            raise CheckDesignerError("A layout library holds CheckDesignerLayout objects.")
        names = [layout.name for layout in layouts]
        if len(names) != len(set(names)):
            raise CheckDesignerError("Layout names in a library must be unique.")
        object.__setattr__(self, "layouts", layouts)

    def names(self) -> Tuple[str, ...]:
        return tuple(layout.name for layout in self.layouts)

    def get(self, name: str) -> CheckDesignerLayout:
        for layout in self.layouts:
            if layout.name == name:
                return layout
        raise CheckDesignerError(f"There is no saved layout called {name!r}.")

    def add(self, layout: CheckDesignerLayout, *, replace: bool = False) -> "LayoutLibrary":
        if not isinstance(layout, CheckDesignerLayout):
            raise CheckDesignerError("A CheckDesignerLayout is required.")
        existing = {item.name: item for item in self.layouts}
        if layout.name in existing and not replace:
            raise CheckDesignerError(f"A layout called {layout.name!r} already exists.")
        existing[layout.name] = layout
        return LayoutLibrary(tuple(existing[name] for name in sorted(existing)))

    def remove(self, name: str) -> "LayoutLibrary":
        if name not in self.names():
            raise CheckDesignerError(f"There is no saved layout called {name!r}.")
        return LayoutLibrary(tuple(layout for layout in self.layouts if layout.name != name))

    def to_dict(self) -> Dict[str, Any]:
        return {"schema": LIBRARY_SCHEMA, "layouts": [layout.to_dict() for layout in self.layouts]}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2) + "\n"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "LayoutLibrary":
        if not isinstance(data, Mapping):
            raise CheckDesignerError("A layout library save must be an object.")
        if set(data) != _LIBRARY_KEYS:
            raise CheckDesignerError("Layout library must contain exactly schema and layouts.")
        if data["schema"] != LIBRARY_SCHEMA:
            raise CheckDesignerError(f"Unsupported layout library schema {data['schema']!r}.")
        raw = data["layouts"]
        if not isinstance(raw, list):
            raise CheckDesignerError("Layout library layouts must be a list.")
        return cls(tuple(CheckDesignerLayout.from_dict(item) for item in raw))

    @classmethod
    def from_json(cls, text: str) -> "LayoutLibrary":
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as error:
            raise CheckDesignerError(f"Layout library is not valid JSON: {error}") from None
        return cls.from_dict(data)

    def save(self, path: Any) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".{target.name}.{os.getpid()}.partial")
        try:
            staged.write_text(self.to_json(), encoding="utf-8")
            os.replace(staged, target)
        finally:
            if staged.exists():
                staged.unlink()
        return target

    @classmethod
    def load(cls, path: Any) -> "LayoutLibrary":
        file = Path(path)
        try:
            return cls.from_json(file.read_text(encoding="utf-8"))
        except OSError as error:
            raise CheckDesignerError(f"Layout library cannot be read: {error}") from None


# --- PDF preview and rendering -------------------------------------------------------

SAMPLE_VALUES = {
    "date": "2026-01-31",
    "payee": "Sample Payee Name",
    "amount": Decimal("1234.56"),
    "memo": "Sample memo",
    "check_number": "SAMPLE",
    "account": "Expense account",
    "voucher_lines": (("Expense account", "sample", Decimal("1234.56")),),
}


def _display_value(field: DesignerField, values: Mapping[str, Any], *, preview: bool) -> list[str]:
    """Lines to draw in one field. Raises for missing or non-fitting real data."""
    raw = values.get(field.name)
    if field.name == "amount":
        if raw in (None, ""):
            if preview:
                return ["**1,234.56**"]
            raise CheckDesignerError("The amount is required for a check.")
        try:
            amount = raw if isinstance(raw, Decimal) else Decimal(str(raw))
        except (InvalidOperation, ValueError):
            raise CheckDesignerError("The amount is not a number.") from None
        if not amount.is_finite():
            raise CheckDesignerError("The amount must be finite.")
        return [f"**{amount:,.2f}**"]
    if field.name == "words":
        if raw in (None, ""):
            amount_raw = values.get("amount")
            if amount_raw not in (None, ""):
                try:
                    amount = amount_raw if isinstance(amount_raw, Decimal) else Decimal(str(amount_raw))
                except (InvalidOperation, ValueError):
                    amount = None
                if amount is not None and amount.is_finite() and amount >= 0:
                    return [amount_in_words(amount) + " dollars"]
            if preview:
                return ["One thousand two hundred thirty-four and 56/100 dollars"]
            raise CheckDesignerError("The amount in words is required for a check.")
        return _value_lines(raw, field.name)
    if field.name == "stub":
        lines = _value_lines(raw, "stub") if raw not in (None, "") else []
        if not lines and values.get("check_number") not in (None, ""):
            lines.append("Check {number}   {date}   {payee}".format(
                number=values.get("check_number", ""), date=values.get("date", ""),
                payee=values.get("payee", "")))
        voucher_lines = values.get("voucher_lines") or ()
        for item in voucher_lines:
            if not isinstance(item, (list, tuple)) or len(item) != 3:
                raise CheckDesignerError("Each voucher line must be (account, description, amount).")
            account, description, amount = item
            try:
                amount = amount if isinstance(amount, Decimal) else Decimal(str(amount))
            except (InvalidOperation, ValueError):
                raise CheckDesignerError("A voucher line amount is not a number.") from None
            lines.append(f"{account}: {description}   {amount:,.2f}")
        if not lines and preview:
            lines = ["Check SAMPLE   2026-01-31   Sample Payee Name",
                     "Expense account: sample   1,234.56"]
        if not lines:
            raise CheckDesignerError("The voucher stub needs text or voucher lines.")
        return lines
    if raw in (None, ""):
        if preview:
            if field.name == "date":
                return ["2026-01-31"]
            if field.name == "payee":
                return ["Sample Payee Name"]
            if field.name == "memo":
                return ["Sample memo"]
            if field.name == "check_number":
                return ["SAMPLE"]
            return [field.label]
        if field.name in REQUIRED_LAYOUT_FIELDS:
            raise CheckDesignerError(f"The {field.name} field is required for a check.")
        return []
    return _value_lines(raw, field.name)


def _value_lines(raw: Any, label: str) -> list[str]:
    if isinstance(raw, (list, tuple)):
        lines = [str(item) for item in raw]
    else:
        lines = str(raw).splitlines() or [str(raw)]
    for line in lines:
        if "\r" in line or "\n" in line:
            raise CheckDesignerError(f"{label} must not contain line breaks inside a line.")
    return lines


def _clip(text: str, width_pt: float, font_size: int) -> str:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    if stringWidth(text, "Helvetica", font_size) <= width_pt:
        return text
    out = text
    while out and stringWidth(out + "...", "Helvetica", font_size) > width_pt:
        out = out[:-1]
    return (out + "...") if out else ""


def render_pdf(layout: CheckDesignerLayout, values: Optional[Mapping[str, Any]] = None, *,
               test_page: bool = False, offset_x_mm: Any = None, offset_y_mm: Any = None,
               show_boxes: bool = False) -> bytes:
    """Render a check/voucher PDF, or a calibration test page when ``test_page`` is true.

    ``offset_x_mm``/``offset_y_mm`` override the layout's saved calibration offsets for one
    render.  The rendered result is a single-page PDF in millimetres.  A physical printer
    must still be calibrated by printing the test page on the real stock and adjusting the
    saved offsets.
    """
    if not isinstance(layout, CheckDesignerLayout):
        raise CheckDesignerError("A CheckDesignerLayout is required.")
    offset_x = layout.offset_x_mm if offset_x_mm is None else _number(
        offset_x_mm, "Printer X offset", allow_negative=True)
    offset_y = layout.offset_y_mm if offset_y_mm is None else _number(
        offset_y_mm, "Printer Y offset", allow_negative=True)
    if abs(offset_x) > MAX_OFFSET_MM or abs(offset_y) > MAX_OFFSET_MM:
        raise CheckDesignerError(f"Printer offset must be between -{MAX_OFFSET_MM} and {MAX_OFFSET_MM} mm.")
    layout._check_bounds(offset_x, offset_y)
    data = dict(SAMPLE_VALUES if values is None else values)
    if test_page:
        data = {**SAMPLE_VALUES, **data}
    try:
        from reportlab.lib.units import mm
        from reportlab.pdfbase.pdfmetrics import stringWidth
        from reportlab.pdfgen import canvas as pdf_canvas
    except ImportError as error:  # pragma: no cover - dependency is pinned for the desktop app
        raise CheckDesignerError("Rendering a check preview needs the reportlab package.") from error

    width_pt = float(layout.page_width_mm) * mm
    height_pt = float(layout.page_height_mm) * mm
    buffer = io.BytesIO()
    pdf = pdf_canvas.Canvas(buffer, pagesize=(width_pt, height_pt), invariant=1)
    pdf.setTitle(f"{layout.name} check preview" if test_page else f"{layout.name} check")
    if test_page:
        pdf.setStrokeColorRGB(0.82, 0.82, 0.82)
        pdf.setLineWidth(0.25)
        # 10 mm calibration grid and centre marks help hold the sheet against check stock.
        x = Decimal("0")
        while x <= layout.page_width_mm:
            px = float(x) * mm
            pdf.line(px, 0, px, height_pt)
            x += Decimal("10")
        y = Decimal("0")
        while y <= layout.page_height_mm:
            py = float(y) * mm
            pdf.line(0, py, width_pt, py)
            y += Decimal("10")
        pdf.setStrokeColorRGB(0.85, 0.1, 0.1)
        centre_x, centre_y = width_pt / 2, height_pt / 2
        pdf.line(centre_x - 6 * mm, centre_y, centre_x + 6 * mm, centre_y)
        pdf.line(centre_x, centre_y - 6 * mm, centre_x, centre_y + 6 * mm)
        pdf.setFillColorRGB(0.35, 0.35, 0.35)
        pdf.setFont("Helvetica", 7)
        pdf.drawString(4 * mm, 3 * mm, f"{layout.name} - test page {layout.page_width_mm} x {layout.page_height_mm} mm"
                       f" offset {offset_x} / {offset_y} mm - NOT A CHECK")
        pdf.setFillColorRGB(0, 0, 0)
    for field in layout.fields:
        left = float(field.x_mm + offset_x) * mm
        top = height_pt - float(field.y_mm + offset_y) * mm
        box_width = float(field.width_mm) * mm
        box_height = float(field.height_mm) * mm
        if test_page or show_boxes:
            pdf.setStrokeColorRGB(0.75, 0.75, 0.75)
            pdf.setLineWidth(0.25)
            pdf.rect(left, top - box_height, box_width, box_height, stroke=1, fill=0)
            if test_page:
                pdf.setFillColorRGB(0.45, 0.45, 0.45)
                pdf.setFont("Helvetica", 6)
                pdf.drawString(left + 1, top + 1.5, field.label)
                pdf.setFillColorRGB(0, 0, 0)
        lines = _display_value(field, data, preview=test_page)
        if not lines:
            continue
        font_size = field.font_size
        line_height = font_size * 1.2
        if len(lines) > 1 and test_page:
            # Test pages show sample text only; keep the first line when the box is compact.
            capacity = int((box_height - font_size) // line_height) + 1
            lines = lines[:max(1, capacity)]
        needed_height = (len(lines) - 1) * line_height + font_size
        if needed_height > box_height + 0.05:
            raise CheckDesignerError(
                f"Text for field {field.name!r} needs {needed_height:.1f} points but the box is {box_height:.1f} points high.")
        pdf.setFont("Helvetica", font_size)
        for index, line in enumerate(lines):
            text = line
            text_width = stringWidth(text, "Helvetica", font_size)
            if text_width > box_width + 0.05:
                if test_page:
                    text = _clip(text, box_width, font_size)
                    text_width = stringWidth(text, "Helvetica", font_size)
                else:
                    raise CheckDesignerError(
                        f"Text for field {field.name!r} is too wide for its box ({field.width_mm} mm).")
            if field.align == "center":
                x_pt = left + (box_width - text_width) / 2
            elif field.align == "right":
                x_pt = left + box_width - text_width
            else:
                x_pt = left
            baseline = top - font_size - index * line_height
            if baseline < top - box_height - 0.05:
                raise CheckDesignerError(f"Text for field {field.name!r} overflows its box.")
            pdf.drawString(x_pt, baseline, text)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def preview_pdf(layout: CheckDesignerLayout, values: Optional[Mapping[str, Any]] = None, *,
                offset_x_mm: Any = None, offset_y_mm: Any = None, test_page: bool = True) -> bytes:
    """Render the layout preview/test page (field boxes, grid, sample values)."""
    return render_pdf(layout, values, test_page=test_page, offset_x_mm=offset_x_mm,
                      offset_y_mm=offset_y_mm, show_boxes=test_page)
