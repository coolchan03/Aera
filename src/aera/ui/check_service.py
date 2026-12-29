"""Writing checks without Qt: amount in words, the page, the numbered register and voiding."""
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from aera import checks
from aera.check_flow import CheckBook, CheckDraft
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def _words(n):
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + (" " + _words(n % 100) if n % 100 else "")
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")):
        if n >= size:
            return f"{_words(n // size)} {name}" + (" " + _words(n % size) if n % size else "")


def amount_in_words(amount):
    cents = int((amount * 100).to_integral_value())
    text = f"{_words(cents // 100)} and {cents % 100:02d}/100"
    return text[0].upper() + text[1:]


def _layout():
    box = lambda name, x, y, w: checks.LayoutField(name, Decimal(x), Decimal(y), Decimal(w), Decimal("6"))
    return checks.CheckLayout(Decimal("216"), Decimal("279"), (
        box("date", "160", "20", "40"), box("payee", "25", "35", "130"), box("amount", "170", "35", "35"),
        box("memo", "25", "65", "90")))


# Where each printed item starts, in millimetres from the page's top-left corner (letter, 216 x 279 mm).
LAYOUT_FIELDS = (("date", "Date"), ("payee", "Payee"), ("amount", "Amount in figures"),
                 ("words", "Amount in words"), ("memo", "Memo"), ("stub", "Voucher stub"))
DEFAULT_LAYOUT = {"date": (160, 20), "payee": (25, 35), "amount": (170, 35), "words": (25, 47), "memo": (25, 65),
                  "stub": (25, 110), "font_size": 11}
PAGE_MM = (216, 279)


def check_layout(workspace):
    """The company's saved check layout, or the standard one."""
    saved = (load_state(CompanyStore(workspace.path)).get("check_layout") or {}).get("layout")
    layout = dict(DEFAULT_LAYOUT)
    if saved:
        layout.update({k: tuple(v) if isinstance(v, list) else v for k, v in saved.items()})
    return layout


def clean_layout(values):
    """A layout from text values (date_x, date_y, ..., font_size), checked to stay on the page."""
    layout = {}
    for key, label in LAYOUT_FIELDS:
        pair = []
        for axis, limit in zip(("x", "y"), PAGE_MM):
            text = str(values.get(f"{key}_{axis}", "")).strip()
            try:
                number = float(text) if text else float(DEFAULT_LAYOUT[key][axis == "y"])
            except ValueError:
                raise ValueError(f"{label}: enter millimetres as a number, not {text!r}") from None
            if not 0 <= number <= limit - 5:
                raise ValueError(f"{label}: {number:g} mm is off the page (0 to {limit - 5} mm)")
            pair.append(number)
        layout[key] = tuple(pair)
    size = str(values.get("font_size", "")).strip() or str(DEFAULT_LAYOUT["font_size"])
    if not size.isdigit() or not 8 <= int(size) <= 14:
        raise ValueError("Font size must be a whole number from 8 to 14")
    layout["font_size"] = int(size)
    return layout


def save_layout(workspace, layout):
    data = {"layout": {k: list(v) if isinstance(v, tuple) else v for k, v in layout.items()}}
    update_group(CompanyStore(workspace.path), "check_layout", dict, lambda _c: (data, data))


def layout_values(layout):
    """Text values for a form, the reverse of clean_layout."""
    values = {"font_size": str(layout["font_size"])}
    for key, _label in LAYOUT_FIELDS:
        values[f"{key}_x"], values[f"{key}_y"] = (f"{n:g}" for n in layout[key])
    return values


def sample_pdf(layout, offset_x=0, offset_y=0):
    """A test page with made-up text, to hold against the check stock. Nothing is recorded."""
    from types import SimpleNamespace
    voucher = SimpleNamespace(number="SAMPLE", date="2026-01-31", payee="Sample Payee Name", amount=Decimal("1234.56"),
                              memo="Sample memo", voucher_lines=(("Expense account", "sample", Decimal("1234.56")),))
    return check_pdf(voucher, offset_x, offset_y, layout)


def check_pdf(voucher, offset_x=0, offset_y=0, layout=None):
    """A one-page letter PDF. Offsets are millimetres, right and down, on top of the layout."""
    layout = layout or DEFAULT_LAYOUT
    size = int(layout.get("font_size", 11))

    def put(at, text, down=0):
        x, y = at
        safe = str(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        left = (x + offset_x) * 72 / 25.4
        bottom = 792 - (y + down + offset_y) * 72 / 25.4
        return f"BT /F1 {size} Tf {left:.2f} {bottom:.2f} Td ({safe}) Tj ET"

    lines = [put(layout["date"], voucher.date), put(layout["payee"], voucher.payee),
             put(layout["amount"], f"**{voucher.amount:,.2f}"),
             put(layout["words"], amount_in_words(voucher.amount) + " dollars"), put(layout["memo"], voucher.memo),
             put(layout["stub"], f"Check {voucher.number}   {voucher.date}   {voucher.payee}")]
    lines += [put(layout["stub"], f"{account}: {text}   {value:,.2f}", 8 + 7 * i)
              for i, (account, text, value) in enumerate(voucher.voucher_lines)]
    content = "\n".join(lines).encode("cp1252", errors="replace")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def book(workspace):
    text = (load_state(CompanyStore(workspace.path)).get("check_book") or {}).get("book")
    return CheckBook.from_json(text) if text else None


def save(workspace, check_book):
    data = {"book": check_book.to_json()}
    update_group(CompanyStore(workspace.path), "check_book", dict, lambda _c: (data, data))


def rows(workspace):
    current = book(workspace)
    return [] if current is None else [(c.number, c.date, c.payee, f"{c.amount:.2f}", c.status)
                                       for c in current.register.checks]


def write(workspace, *, payee, amount, day, memo, account, first_number, offset_x=0, offset_y=0):
    """(the next check book, its PDF). Nothing is saved until the caller has kept the PDF."""
    try:
        value = Decimal(str(amount).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError("check the amount") from None
    offsets = float(offset_x or 0), float(offset_y or 0)
    day = date.fromisoformat(str(day).strip()).isoformat()
    current = book(workspace) or CheckBook.open("Operating bank", int(first_number), _layout())
    draft = CheckDraft(f"D{current.register.next_number}", str(payee).strip(), value, day, memo,
                       ((account or "Expense", "check", value),))
    current = current.print_check(draft)
    return current, check_pdf(current.vouchers[-1], *offsets, check_layout(workspace))


def void(workspace, number, reason):
    current = book(workspace)
    if current is None:
        raise ValueError("There are no checks.")
    save(workspace, current.void_check(int(number), "administrator", reason, "desktop"))


def positive_pay(workspace):
    """Generic CSV export, kept for callers with no saved bank profile."""
    current = book(workspace)
    if current is None:
        raise ValueError("There are no checks to export.")
    return checks.positive_pay_csv(current.register)


# --- designer layouts, printer calibration and bank positive-pay profiles ------------------------------

# The record envelope only accepts registered group names. Designer layouts and bank profiles share the
# existing "check_layout" group under their own keys, so the legacy "layout" entry stays untouched.
DESIGNER_GROUP = "check_layout"
POSITIVE_PAY_GROUP = "check_layout"
DESIGNER_KEY = "designer"
DESIGNER_LIBRARY_KEY = "designer_layouts"
POSITIVE_PAY_KEY = "positive_pay_profiles"
DESIGNER_FIELDS = (("date", "Date"), ("payee", "Payee"), ("amount", "Amount in figures"),
                   ("words", "Amount in words"), ("memo", "Memo"), ("stub", "Voucher stub"),
                   ("check_number", "Check number"))
PAGE_CHOICES = (("letter", "Letter (full page, 215.9 x 279.4 mm)"),
                ("a4", "A4 (full page, 210 x 297 mm)"),
                ("check_letter", "Letter check stock (215.9 x 88.9 mm)"),
                ("check_a4", "A4 check stock (210 x 99 mm)"))


def _designer_module():
    from aera import check_designer
    return check_designer


def _from_old_layout(workspace):
    """Turn the legacy layout record into a designer layout, so one saved position drives both."""
    from dataclasses import replace as _replace
    designer = _designer_module()
    old = check_layout(workspace)
    size = int(old.get("font_size", 11))
    boxes = {
        "date": (old["date"], (40, 6), "left"),
        "payee": (old["payee"], (130, 6), "left"),
        "amount": (old["amount"], (35, 6), "right"),
        "words": (old["words"], (180, 6), "left"),
        "memo": (old["memo"], (90, 6), "left"),
        "stub": (old["stub"], (180, 40), "left"),
    }
    fields = []
    for name, label in DESIGNER_FIELDS:
        if name not in boxes:
            continue
        (x, y), (width, height), align = boxes[name]
        fields.append(designer.DesignerField(name, designer.Decimal(str(x)), designer.Decimal(str(y)),
                                             designer.Decimal(str(width)), designer.Decimal(str(height)),
                                             label, size, align))
    return designer.CheckDesignerLayout("Company check layout", tuple(fields),
                                       designer.Decimal(str(PAGE_MM[0])), designer.Decimal(str(PAGE_MM[1])),
                                       "custom")


def designer_library(workspace):
    """All saved layouts, including the current layout. A new company gets the standard layout."""
    designer = _designer_module()
    saved = load_state(CompanyStore(workspace.path)).get(DESIGNER_GROUP) or {}
    try:
        library = (designer.LayoutLibrary.from_dict(saved[DESIGNER_LIBRARY_KEY])
                   if saved.get(DESIGNER_LIBRARY_KEY) else None)
    except (ValueError, KeyError, TypeError):
        library = None
    library = library or designer.LayoutLibrary()
    current = designer_layout(workspace)
    if current.name not in library.names():
        try:
            library = library.add(current)
        except ValueError:
            pass
    return library


def designer_layout(workspace):
    """The company's saved CheckDesignerLayout, or the standard/legacy one converted to it."""
    designer = _designer_module()
    saved = (load_state(CompanyStore(workspace.path)).get(DESIGNER_GROUP) or {}).get(DESIGNER_KEY)
    if saved:
        try:
            return (designer.CheckDesignerLayout.from_json(saved) if isinstance(saved, str)
                    else designer.CheckDesignerLayout.from_dict(saved))
        except (ValueError, TypeError):
            pass
    return _from_old_layout(workspace)


def has_designer(workspace):
    """True when a designer layout has been saved for this company."""
    return bool((load_state(CompanyStore(workspace.path)).get(DESIGNER_GROUP) or {}).get(DESIGNER_KEY))


def save_designer_layout(workspace, layout):
    """Save one named CheckDesignerLayout as both the current layout and a member of the library."""
    designer = _designer_module()
    if not isinstance(layout, designer.CheckDesignerLayout):
        raise ValueError("A CheckDesignerLayout is required.")
    library = designer_library(workspace).add(layout, replace=True)
    store = CompanyStore(workspace.path)

    def change(current):
        data = dict(current or {})
        data[DESIGNER_KEY] = layout.to_dict()
        data[DESIGNER_LIBRARY_KEY] = library.to_dict()
        return data, data

    update_group(store, DESIGNER_GROUP, dict, change)
    return layout


def designer_values(layout):
    """Flat text values for a designer form: field positions, sizes, alignment, page and offsets."""
    values = {"name": layout.name, "page_preset": layout.page_preset,
              "offset_x": str(layout.offset_x_mm), "offset_y": str(layout.offset_y_mm)}
    for field in layout.fields:
        values[f"{field.name}_x"] = str(field.x_mm)
        values[f"{field.name}_y"] = str(field.y_mm)
        values[f"{field.name}_width"] = str(field.width_mm)
        values[f"{field.name}_height"] = str(field.height_mm)
        values[f"{field.name}_font_size"] = str(field.font_size)
        values[f"{field.name}_align"] = field.align
    return values


def clean_designer_values(values, base=None):
    """Build a validated CheckDesignerLayout from form/dict values, starting from ``base``.

    Any field not present in ``values`` keeps its value from ``base`` (or the standard layout).
    An optional page_preset resets the page size; positions that then fall outside the page are refused.
    """
    from dataclasses import replace as _replace
    designer = _designer_module()
    base = base or designer.default_check_layout()
    if isinstance(base, dict):
        base = clean_designer_values(base, designer.default_check_layout())
    preset = str(values.get("page_preset", base.page_preset) or base.page_preset).strip()
    if preset in designer.PAGE_PRESETS:
        page_width, page_height = designer.PAGE_PRESETS[preset]
    else:
        preset, page_width, page_height = base.page_preset, base.page_width_mm, base.page_height_mm
    fields = []
    for field in base.fields:
        changes = {}
        for attr, key, parser in (("x_mm", f"{field.name}_x", "number"),
                                  ("y_mm", f"{field.name}_y", "number"),
                                  ("width_mm", f"{field.name}_width", "number"),
                                  ("height_mm", f"{field.name}_height", "number"),
                                  ("font_size", f"{field.name}_font_size", "font"),
                                  ("align", f"{field.name}_align", "align")):
            if key not in values:
                continue
            raw = values[key]
            if parser == "number":
                changes[attr] = designer._number(raw, f"{field.name} {attr.replace('_mm', '')}")
            elif parser == "font":
                text = str(raw).strip()
                if not text.isdigit():
                    raise ValueError(f"{field.name} font size must be a whole number from 8 to 14")
                changes[attr] = int(text)
            else:
                changes[attr] = str(raw).strip()
        fields.append(_replace(field, **changes) if changes else field)
    offset_x = designer._number(values.get("offset_x", base.offset_x_mm), "Printer X offset", allow_negative=True)
    offset_y = designer._number(values.get("offset_y", base.offset_y_mm), "Printer Y offset", allow_negative=True)
    name = str(values.get("name", base.name) or base.name).strip() or base.name
    return designer.CheckDesignerLayout(name, tuple(fields), page_width, page_height, preset,
                                       offset_x, offset_y)


def sample_designer_pdf(layout, offset_x=None, offset_y=None):
    """Calibration test page with boxes and sample text for a designer layout."""
    return _designer_module().render_pdf(layout, test_page=True, offset_x_mm=offset_x, offset_y_mm=offset_y,
                                         show_boxes=True)


def write_designed(workspace, *, payee, amount, day, memo, account, first_number,
                   layout=None, offset_x=None, offset_y=None):
    """(next check book, PDF) rendered from the saved designer layout. Nothing is saved until the caller keeps the PDF."""
    try:
        value = Decimal(str(amount).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError("check the amount") from None
    day = date.fromisoformat(str(day).strip()).isoformat()
    layout = layout or designer_layout(workspace)
    current = book(workspace)
    if current is None:
        current = CheckBook.open_designer("Operating bank", int(first_number), layout)
    else:
        current = current.with_designer_layout(layout)
    draft = CheckDraft(f"D{current.register.next_number}", str(payee).strip(), value, day, memo,
                       ((account or "Expense", "check", value),))
    current = current.print_check(draft)
    pdf = current.render_check_pdf(current.vouchers[-1], layout, offset_x_mm=offset_x, offset_y_mm=offset_y)
    return current, pdf


def positive_pay_library(workspace):
    """Saved bank positive-pay profiles. Empty until profiles are supplied from a bank's specification."""
    from aera import positive_pay as pp
    saved = (load_state(CompanyStore(workspace.path)).get(POSITIVE_PAY_GROUP) or {}).get(POSITIVE_PAY_KEY)
    if not saved:
        return pp.PositivePayLibrary()
    try:
        return pp.PositivePayLibrary.from_dict(saved)
    except (ValueError, TypeError):
        return pp.PositivePayLibrary()


def save_positive_pay_profile(workspace, profile):
    """Save or replace one PositivePayProfile under its name. Refuses invalid profiles."""
    from aera import positive_pay as pp
    if not isinstance(profile, pp.PositivePayProfile):
        raise ValueError("A PositivePayProfile is required.")
    library = positive_pay_library(workspace).add(profile, replace=True)
    store = CompanyStore(workspace.path)

    def change(current):
        data = dict(current or {})
        data[POSITIVE_PAY_KEY] = library.to_dict()
        return data, data

    update_group(store, POSITIVE_PAY_GROUP, dict, change)
    return profile


def delete_positive_pay_profile(workspace, name):
    from aera import positive_pay as pp
    library = positive_pay_library(workspace).remove(str(name))
    store = CompanyStore(workspace.path)

    def change(current):
        data = dict(current or {})
        data[POSITIVE_PAY_KEY] = library.to_dict()
        return data, data

    update_group(store, POSITIVE_PAY_GROUP, dict, change)
    return library


def positive_pay_profile_values(profile=None):
    """Form-friendly text values for one profile, blank except the common defaults."""
    from aera import positive_pay as pp
    profile = profile or pp.PositivePayProfile("Bank profile", (
        pp.PositivePayField("account"), pp.PositivePayField("check_number"),
        pp.PositivePayField("issue_date"), pp.PositivePayField("amount"), pp.PositivePayField("status")))
    return {"name": profile.name, "bank_name": profile.bank_name, "format": profile.format,
            "delimiter": profile.delimiter, "date_format": profile.date_format,
            "amount_places": str(profile.amount_places), "amount_style": profile.amount_style,
            "void_mode": profile.void_mode, "include_voids": "1" if profile.include_voids else "0",
            "column_header": "1" if profile.column_header else "0",
            "issued_code": profile.issued_code, "void_code": profile.void_code,
            "fields": ", ".join(f.source for f in profile.fields),
            "widths": ", ".join("" if f.width is None else str(f.width) for f in profile.fields),
            "aligns": ", ".join(f.align for f in profile.fields),
            "headers": ", ".join(f.header for f in profile.fields),
            "header_lines": "\n".join(profile.header_lines), "trailer_template": profile.trailer_template,
            "line_ending": "CRLF" if profile.line_ending == "\r\n" else "LF"}


def _flag(value, default=True):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "y", "on", "include")


def clean_positive_pay_profile(values):
    """Build a validated PositivePayProfile from form values. Raises ValueError naming bad input."""
    from aera import positive_pay as pp
    values = dict(values or {})
    fields_text = [part.strip() for part in str(values.get("fields", "")).split(",") if part.strip()]
    if not fields_text:
        fields_text = [part.strip() for part in positive_pay_profile_values()["fields"].split(",") if part.strip()]
    widths = [part.strip() for part in str(values.get("widths", "")).split(",")]
    aligns = [part.strip() for part in str(values.get("aligns", "")).split(",")]
    headers = [part.strip() for part in str(values.get("headers", "")).split(",")]
    format_name = str(values.get("format", "delimited")).strip() or "delimited"
    fields = []
    for index, source in enumerate(fields_text):
        width_text = widths[index] if index < len(widths) else ""
        if width_text:
            try:
                width = int(width_text)
            except ValueError:
                raise ValueError(f"Width for {source} must be a whole number") from None
        else:
            width = None
        fields.append(pp.PositivePayField(
            source, headers[index] if index < len(headers) and headers[index] else source,
            width if format_name == "fixed" else None,
            aligns[index] if index < len(aligns) and aligns[index] in ("left", "right") else "left"))
    try:
        places = int(str(values.get("amount_places", "2")).strip() or "2")
    except ValueError:
        raise ValueError("Amount places must be a whole number from 0 to 6") from None
    header_lines = values.get("header_lines", "")
    if isinstance(header_lines, str):
        header_lines = header_lines.splitlines()
    line_ending = "\r\n" if str(values.get("line_ending", "LF")).strip().upper() == "CRLF" else "\n"
    try:
        return pp.PositivePayProfile(
            name=str(values.get("name", "")).strip(), bank_name=str(values.get("bank_name", "")).strip(),
            format=format_name, fields=tuple(fields),
            delimiter=str(values.get("delimiter", ",") or ","),
            date_format=str(values.get("date_format", "%Y-%m-%d")).strip(),
            amount_places=places, amount_style=str(values.get("amount_style", "decimal")).strip(),
            void_mode=str(values.get("void_mode", "status")).strip(),
            include_voids=_flag(values.get("include_voids"), True),
            issued_code=str(values.get("issued_code", "") or "").strip(),
            void_code=str(values.get("void_code", "") or "").strip(),
            column_header=_flag(values.get("column_header"), True),
            header_lines=tuple(str(line) for line in header_lines),
            trailer_template=str(values.get("trailer_template", "") or ""), line_ending=line_ending)
    except ValueError as error:
        raise ValueError(str(error)) from None


def positive_pay_with_profile(workspace, name=None):
    """Render positive pay using a saved bank profile, or the generic CSV when none is chosen."""
    current = book(workspace)
    if current is None:
        raise ValueError("There are no checks to export.")
    if not name:
        return checks.positive_pay_csv(current.register)
    profile = positive_pay_library(workspace).get(name)
    return current.render_positive_pay(profile)


def export_positive_pay_file(workspace, path, name=None):
    """Write positive-pay output for a saved profile (or generic CSV) atomically."""
    import os
    text = positive_pay_with_profile(workspace, name)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_name(f".{target.name}.{os.getpid()}.partial")
    try:
        staged.write_text(text, encoding="utf-8", newline="")
        os.replace(staged, target)
    finally:
        if staged.exists():
            staged.unlink()
    return target
