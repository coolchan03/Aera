"""Fill the official IRS Form W-2 and Form W-3 PDFs from saved Aera figures.

Aera does not ship the official PDFs. The supported official forms are downloaded once from
irs.gov into a local cache folder (``AERA_IRS_FORM_DIR`` when set, otherwise the user config
folder under ``irs_forms``). Revision years 2026 and 2027 are supported:

- 2026: https://www.irs.gov/pub/irs-prior/fw2--2026.pdf and fw3--2026.pdf
- 2027: https://www.irs.gov/pub/irs-pdf/fw2.pdf and fw3.pdf

Before anything is written, every page of the cached PDF is read and its printed revision year
must match the requested year. Field positions are matched by geometry (paper coordinates of each
widget on the page), so the same code fills every copy and both supported revisions. If a box
cannot be found exactly once on a copy, the fill is refused and no PDF is written.

Figures come only from ``aera.tax_forms.w2_rows`` and ``aera.tax_forms.w3_summary`` (which use
saved pay-run results) and ``aera.tax_forms.load_form_info``. Employee SSN, address, control
number and name parts are typed at fill time (as ``employee_fields``) and are NOT saved.

Copies filled on Form W-2 (top form of the two forms printed on each page):
Copy 1, Copy B, Copy C, Copy 2 and Copy D. Copy A is NOT filled: a self-printed Copy A is not
scannable and is not acceptable for filing with the SSA. Use SSA Business Services Online or
another e-file option, or the official preprinted Copy A. The bottom form on each page is left
blank. Signature areas are left blank. Checkboxes (box 13 and box 7-type indicators) and boxes
Aera does not track are left blank with warnings, never shown as zero.
"""
import logging
import os
import re
import tempfile
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path

from aera import irs_forms
from aera.irs_forms import IrsFormError

SUPPORTED_YEARS = (2026, 2027)
CENT = Decimal("0.01")
_W2_URLS = {2026: "https://www.irs.gov/pub/irs-prior/fw2--2026.pdf",
            2027: "https://www.irs.gov/pub/irs-pdf/fw2.pdf"}
_W3_URLS = {2026: "https://www.irs.gov/pub/irs-prior/fw3--2026.pdf",
            2027: "https://www.irs.gov/pub/irs-pdf/fw3.pdf"}
_W2_REVISION = re.compile(r"Form W-2 Wage and Tax Statement (20\d\d)")
_W3_REVISION = re.compile(r"Form (20\d\d)\s*W-3\s+Transmittal")
_W2_COPY_MARKERS = (("A", "Copy A\u2014For Social Security Administration"),
                    ("1", "Copy 1\u2014For State, City, or Local Tax Department"),
                    ("B", "Copy B\u2014To Be Filed With Employee"),
                    ("C", "Copy C\u2014For EMPLOYEE"),
                    ("2", "Copy 2\u2014To Be Filed With Employee"),
                    ("D", "Copy D\u2014For Employer"))
W2_FILLED_COPIES = ("1", "B", "C", "2", "D")
W2_SKIPPED_COPIES = ("A",)
W3_SKIPPED_COPIES = ("A",)

# Semantic field maps. For W-2, x/y/width are the paper coordinates (points) of the TOP form on
# each copy page; the bottom form repeats the layout 396 points lower. They were read from the
# 2026 and 2027 official PDFs (same geometry for both).
FIELD_MAP_W2 = {
    "employee_ssn": {"label": "Box a Employee's social security number", "x": 153.2, "y": 732.0, "w": 125.6},
    "employer_ein": {"label": "Box b Employer identification number (EIN)", "x": 38.0, "y": 708.0, "w": 292.2},
    "box1": {"label": "Box 1 Wages, tips, other compensation", "x": 333.2, "y": 708.0, "w": 118.4},
    "box2": {"label": "Box 2 Federal income tax withheld", "x": 455.6, "y": 708.0, "w": 118.4},
    "employer_name_address": {"label": "Box c Employer's name, address, and ZIP code", "x": 38.0, "y": 636.0, "w": 292.2},
    "box3": {"label": "Box 3 Social security wages", "x": 332.2, "y": 684.0, "w": 120.4},
    "box4": {"label": "Box 4 Social security tax withheld", "x": 454.6, "y": 684.0, "w": 119.4},
    "box5": {"label": "Box 5 Medicare wages and tips", "x": 332.2, "y": 660.0, "w": 120.4},
    "box6": {"label": "Box 6 Medicare tax withheld", "x": 454.6, "y": 660.0, "w": 119.4},
    "control_number": {"label": "Box d Control number", "x": 38.0, "y": 612.0, "w": 292.2},
    "first_name": {"label": "Box e Employee's first name and initial", "x": 38.0, "y": 588.0, "w": 133.8},
    "last_name": {"label": "Box e Last name", "x": 173.8, "y": 588.0, "w": 134.8},
    "suffix": {"label": "Box e Suff.", "x": 310.6, "y": 588.0, "w": 19.6},
    "employee_address": {"label": "Box f Employee's address and ZIP code", "x": 38.0, "y": 516.0, "w": 292.2},
    "state": {"label": "Box 15 State", "x": 38.0, "y": 480.0, "w": 25.8},
    "employer_state_id": {"label": "Box 15 Employer's state ID number", "x": 65.8, "y": 480.0, "w": 127.6},
    "box16": {"label": "Box 16 State wages, tips, etc.", "x": 195.4, "y": 480.0, "w": 84.4},
    "box17": {"label": "Box 17 State income tax", "x": 281.8, "y": 480.0, "w": 77.2},
}
W2_BOTTOM_OFFSET = 396.0
W2_UNTRACKED = (("Box 7", "Social security tips"), ("Box 8", "Allocated tips"),
                ("Box 10", "Dependent care benefits"), ("Box 11", "Nonqualified plans"),
                ("Box 12a-12d", "Codes and amounts"),
                ("Box 13", "Statutory employee, retirement plan, third-party sick pay checkboxes"),
                ("Box 14a", "Other"), ("Box 14b", "Treasury Tipped Occupation Code(s)"),
                ("Box 14c", "Saver's Match"), ("Boxes 18-20", "Local wages, local income tax and locality name"))
W2_EMPLOYEE_KEYS = ("ssn", "address", "control_number", "first_name", "last_name", "suffix")
_SUFFIXES = {"JR", "JR.", "SR", "SR.", "II", "III", "IV", "V"}

# Form W-3: one row of boxes on page 2 of the official PDF.
FIELD_MAP_W3 = {
    "total_forms": {"label": "Box c Total number of Forms W-2", "x": 37.0, "y": 660.0, "w": 113.2},
    "box1": {"label": "Box 1 Wages, tips, other compensation", "x": 267.4, "y": 660.0, "w": 152.8},
    "box2": {"label": "Box 2 Federal income tax withheld", "x": 422.2, "y": 660.0, "w": 152.8},
    "employer_ein": {"label": "Box e Employer identification number (EIN)", "x": 37.0, "y": 636.0, "w": 228.4},
    "box3": {"label": "Box 3 Social security wages", "x": 267.4, "y": 636.0, "w": 152.8},
    "box4": {"label": "Box 4 Social security tax withheld", "x": 422.2, "y": 636.0, "w": 152.8},
    "employer_name": {"label": "Box f Employer's name", "x": 37.0, "y": 612.0, "w": 228.4},
    "box5": {"label": "Box 5 Medicare wages and tips", "x": 267.4, "y": 612.0, "w": 152.8},
    "box6": {"label": "Box 6 Medicare tax withheld", "x": 422.2, "y": 612.0, "w": 152.8},
    "employer_address": {"label": "Box g Employer's address and ZIP code", "x": 37.0, "y": 552.0, "w": 228.4},
    "box16": {"label": "Box 16 State wages, tips, etc.", "x": 37.0, "y": 468.0, "w": 113.2},
    "box17": {"label": "Box 17 State income tax", "x": 152.2, "y": 468.0, "w": 113.2},
}
W3_UNTRACKED = (("Box a", "Control number"), ("Box b", "Kind of payer checkboxes"),
                ("Box d", "Establishment number"), ("Box h", "Other EIN used this year"),
                ("Boxes 7-14", "Tips, allocated tips, dependent care, nonqualified plans, deferred "
                               "compensation, third-party sick pay and box 12a/12b"),
                ("Box 15", "State and employer's state ID number"),
                ("Boxes 18-19", "Local wages and local income tax"),
                ("Signature area", "Contact person, phone, fax, email, title, date and signature"))


class W2FormError(IrsFormError):
    """The official W-2/W-3 form cannot be read, checked, mapped or filled. Nothing was written."""


def _year(value):
    if isinstance(value, bool):
        raise W2FormError("Year must be a whole number; 2026 and 2027 are supported.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise W2FormError("Year must be a whole number; 2026 and 2027 are supported.") from None
    if str(value).strip() != str(number) or number not in SUPPORTED_YEARS:
        raise W2FormError(f"Year {value!r} is not supported for the official W-2/W-3 PDFs. "
                          "Supported years: 2026 and 2027.")
    return number


def _text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise W2FormError(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise W2FormError(f"{label} is required.")
    if len(clean) > limit:
        raise W2FormError(f"{label} must be at most {limit} characters.")
    if "\x00" in clean:
        raise W2FormError(f"{label} contains a control character.")
    return clean


def _money(value, label):
    if not isinstance(value, Decimal) or isinstance(value, bool) or not value.is_finite() or value < 0:
        raise W2FormError(f"{label} must be a non-negative finite Decimal from the saved rows.")
    return value.quantize(CENT)


def _money_text(value):
    return format(value, "f")


def _clean_info(form_info):
    if not isinstance(form_info, dict):
        raise W2FormError("Form setup is missing. Save the employer form setup first.")
    name = _text(form_info.get("employer_name"), "Employer name", 120, True)
    ein = _text(form_info.get("employer_ein"), "Employer EIN", 20, True)
    address = _text(form_info.get("employer_address"), "Employer address", 300)
    state_id = _text(form_info.get("state_id"), "State ID", 40)
    return {"employer_name": name, "employer_ein": ein, "employer_address": address,
            "state_id": state_id}


def _normalise(text):
    return " ".join((text or "").split())


def _revision_year(kind, path):
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise W2FormError("pypdf is required to read and fill official form PDFs.") from error
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(str(path))
        full = _normalise(" ".join((page.extract_text() or "") for page in reader.pages))
    except Exception as error:
        raise W2FormError(f"The official form PDF at {path} cannot be read: {error}") from None
    regex = _W2_REVISION if kind == "w2" else _W3_REVISION
    found = regex.search(full)
    return int(found.group(1)) if found else None


def _download(url, target):
    request = urllib.request.Request(url, headers={"User-Agent": "Aera-Desktop"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read()
    if not data.startswith(b"%PDF"):
        raise W2FormError(f"The download from {url} is not a PDF.")
    target.write_bytes(data)


def _find_form(kind, year, folder=None, fetch=None):
    base, urls, name = ("fw2", _W2_URLS, "Form W-2") if kind == "w2" else ("fw3", _W3_URLS, "Form W-3")
    cache = Path(folder) if folder is not None else irs_forms.default_cache_dir()
    candidates = [cache / f"{base}-{year}.pdf", cache / f"{base}.pdf"]
    for candidate in candidates:
        if candidate.is_file():
            if _revision_year(kind, candidate) == year:
                return candidate
    target = candidates[0]
    url = urls[year]
    fetcher = fetch or _download
    try:
        cache.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=cache)
        os.close(handle)
        temp = Path(temp_name)
        try:
            fetcher(url, temp)
            if not temp.is_file() or not temp.read_bytes().startswith(b"%PDF"):
                raise W2FormError(f"The download from {url} is not a PDF.")
            if _revision_year(kind, temp) != year:
                raise W2FormError(
                    f"The PDF at {url} is not the {year} revision of the official {name}. "
                    "Aera did not fill it because the boxes may have changed.")
            temp.replace(target)
        finally:
            if temp.exists():
                temp.unlink()
    except W2FormError:
        raise
    except (OSError, urllib.error.URLError) as error:
        raise W2FormError(
            f"The official {name} for {year} is not downloaded and cannot be fetched now "
            f"({error}). Download {url} and save it as {target}, then try again.") from None
    return target


def _res_json(obj):
    from pypdf.generic import IndirectObject
    return obj.get_object() if isinstance(obj, IndirectObject) else obj


def _qualified(widget):
    parts = []
    node = widget
    for _ in range(10):
        if node is None:
            break
        title = node.get("/T")
        if title is not None:
            parts.append(str(title))
        parent = node.get("/Parent")
        node = _res_json(parent) if parent is not None else None
    return ".".join(reversed(parts))


def _widgets(page):
    found = []
    for item in page.get("/Annots") or []:
        widget = _res_json(item)
        if str(widget.get("/Subtype")) != "/Widget":
            continue
        title = widget.get("/T")
        if title is None and widget.get("/Parent") is not None:
            title = _res_json(widget.get("/Parent")).get("/T")
        rect = [round(float(value), 1) for value in widget.get("/Rect", [])]
        found.append({"short": str(title or ""), "qualified": _qualified(widget),
                      "rect": rect, "ft": str(widget.get("/FT") or "")})
    return found


def _match(page_widgets, spec, *, offset=0.0, tolerance_xy=3.0, tolerance_w=6.0):
    matches = []
    for widget in page_widgets:
        if widget["ft"] != "/Tx":
            continue
        x, y, x2, y2 = widget["rect"]
        norm_y = y + offset
        if abs(x - spec["x"]) <= tolerance_xy and abs(norm_y - spec["y"]) <= tolerance_xy \
                and abs((x2 - x) - spec["w"]) <= tolerance_w:
            matches.append(widget)
    return matches


def _copy_label(page):
    text = _normalise(page.extract_text() or "")
    for label, marker in _W2_COPY_MARKERS:
        if marker in text:
            return label
    return None


def _resolve_w2(year, folder=None, fetch=None):
    """Read the official W-2 PDF and return (path, {copy: {semantic: qualified_name}})."""
    path = _find_form("w2", year, folder, fetch)
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    reader = PdfReader(str(path))
    mapping = {}
    for page in reader.pages:
        widgets = _widgets(page)
        if not widgets:
            continue
        copy = _copy_label(page)
        if copy is None:
            raise W2FormError("A page of the official Form W-2 has fields that do not match any "
                              "known copy (Copy 1, B, C, 2 or D). Nothing was filled.")
        if copy in W2_SKIPPED_COPIES:
            continue
        names = {}
        for semantic, spec in FIELD_MAP_W2.items():
            matches = _match(widgets, spec)
            if len(matches) != 1:
                raise W2FormError(
                    f"Copy {copy} of the official Form W-2 does not have exactly one field for "
                    f"{spec['label']} (found {len(matches)}). The PDF layout changed; nothing "
                    "was filled.")
            names[semantic] = matches[0]["qualified"]
        mapping[copy] = names
    if set(mapping) != set(W2_FILLED_COPIES):
        raise W2FormError("The official Form W-2 does not contain the expected copies "
                          f"({', '.join(W2_FILLED_COPIES)}; found {', '.join(sorted(mapping)) or 'none'}). "
                          "Nothing was filled.")
    return path, mapping


def _resolve_w3(year, folder=None, fetch=None):
    path = _find_form("w3", year, folder, fetch)
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    reader = PdfReader(str(path))
    for page in reader.pages:
        widgets = _widgets(page)
        if not widgets:
            continue
        names = {}
        for semantic, spec in FIELD_MAP_W3.items():
            matches = _match(widgets, spec)
            if len(matches) != 1:
                raise W2FormError(
                    "The official Form W-3 does not have exactly one field for "
                    f"{spec['label']} (found {len(matches)}). The PDF layout changed; nothing "
                    "was filled.")
            names[semantic] = matches[0]["qualified"]
        return path, names
    raise W2FormError("The official Form W-3 has no fillable fields. Nothing was filled.")


def field_map_w2(year, folder=None, fetch=None):
    """Resolved map for the supported official W-2: {copy: {semantic: full field name}}."""
    _year(year)
    return _resolve_w2(_year(year), folder, fetch)[1]


def field_map_w3(year, folder=None, fetch=None):
    """Resolved map for the supported official W-3: {semantic: full field name}."""
    _year(year)
    return _resolve_w3(_year(year), folder, fetch)[1]


def _split_name(name, overrides, warnings):
    first = overrides.get("first_name", "")
    last = overrides.get("last_name", "")
    suffix = overrides.get("suffix", "")
    source = name.strip()
    if not source and not (first or last):
        raise W2FormError("Employee name is empty.")
    if first and last:
        if suffix:
            warnings.append("Box e suffix was typed by the user.")
        return first, last, suffix
    parts = source.split()
    split_first = split_last = split_suffix = ""
    if source:
        if "," in source:
            before, after = source.split(",", 1)
            split_last = before.strip()
            rest = after.split()
        else:
            rest = list(parts)
        if rest and rest[-1].upper() in _SUFFIXES:
            split_suffix = rest.pop()
        if rest:
            split_first = " ".join(rest)
        if not split_last:
            tokens = source.split()
            if tokens and tokens[-1].upper() in _SUFFIXES:
                split_suffix = tokens.pop()
            if tokens:
                split_last = tokens[-1]
                split_first = " ".join(tokens[:-1]) if len(tokens) > 1 else ""
        if not split_last:
            split_last = source
            split_first = ""
    first = first or split_first
    last = last or split_last
    suffix = suffix or split_suffix
    if not last:
        raise W2FormError("Employee last name is empty.")
    if source and not (overrides.get("first_name") or overrides.get("last_name")):
        warnings.append("Box e name was split from the payroll employee name at spaces/comma; "
                        "check first name, last name and suffix before filing.")
    return first, last, suffix


def _clean_employee_fields(employee_fields):
    if employee_fields is None:
        employee_fields = {}
    if not isinstance(employee_fields, dict):
        raise W2FormError("Employee fields must be a mapping.")
    unknown = sorted(set(employee_fields) - set(W2_EMPLOYEE_KEYS))
    if unknown:
        raise W2FormError(f"Unknown employee field(s): {', '.join(unknown)}.")
    limits = {"ssn": 20, "address": 300, "control_number": 40,
              "first_name": 60, "last_name": 60, "suffix": 10}
    return {key: _text(employee_fields.get(key), f"Employee {key.replace('_', ' ')}", limit)
            for key, limit in limits.items()}


def w2_values(row, form_info, year, employee_fields=None):
    """Semantic box values and warnings for one W-2 row. No PDF or network is needed."""
    wanted = _year(year)
    info = _clean_info(form_info)
    typed = _clean_employee_fields(employee_fields)
    if not isinstance(row, dict) or not isinstance(row.get("boxes"), dict):
        raise W2FormError("W-2 row must be one row from tax_forms.w2_rows.")
    boxes = row["boxes"]
    missing = [key for key in ("1", "2", "3", "4", "5", "6", "15", "16", "17") if key not in boxes]
    if missing:
        raise W2FormError(f"W-2 row is missing box(es): {', '.join(missing)}.")
    money = {key: _money(boxes[key], f"Box {key}") for key in ("1", "2", "3", "4", "5", "6")}
    state = boxes.get("15")
    if not isinstance(state, str):
        raise W2FormError("Box 15 state must be text.")
    state = state.strip().upper()
    box16 = boxes.get("16")
    box17 = boxes.get("17")
    warnings = []
    multi = state == "MULTI" or box16 is None or box17 is None
    values = {"employee_ssn": typed["ssn"], "employer_ein": info["employer_ein"],
              "control_number": typed["control_number"],
              "employee_address": typed["address"]}
    employer_lines = [line for line in (info["employer_name"], info["employer_address"]) if line]
    values["employer_name_address"] = "\n".join(employer_lines)
    for key, box in (("box1", "1"), ("box2", "2"), ("box3", "3"), ("box4", "4"),
                     ("box5", "5"), ("box6", "6")):
        values[key] = _money_text(money[box])
    if multi:
        values["state"] = ""
        values["box16"] = ""
        values["box17"] = ""
        warnings.append("Employee worked in more than one state or state boxes are missing; "
                        "Boxes 15-17 on the W-2 are left blank.")
    else:
        if len(state) != 2 or not state.isalpha():
            raise W2FormError("Box 15 state must be a two-letter code or MULTI.")
        values["state"] = state
        values["box16"] = _money_text(_money(box16, "Box 16"))
        values["box17"] = _money_text(_money(box17, "Box 17"))
        values["employer_state_id"] = info["state_id"]
    first, last, suffix = _split_name(str(row.get("name") or ""), typed, warnings)
    values["first_name"] = first
    values["last_name"] = last
    values["suffix"] = suffix
    if not typed["ssn"]:
        warnings.append("Employee SSN is blank; type it before filing.")
    if not typed["address"]:
        warnings.append("Employee address is blank; type it before filing.")
    if not info["employer_address"]:
        warnings.append("Employer address is blank in the form setup.")
    warnings.extend([
        "Copy A is NOT filled: a self-printed Copy A is not scannable and cannot be filed with "
        "the SSA. Use SSA e-file or official forms for Copy A.",
        "Only the top form on each page of the official W-2 PDF is filled; the bottom form on "
        "each page is blank. Copies 1, B, C, 2 and D are filled.",
        "Boxes Aera does not track are blank, and no checkboxes are marked: "
        + "; ".join(f"{box} {label}" for box, label in W2_UNTRACKED) + ".",
        "Signature areas are blank; the employer signs.",
    ])
    warnings.extend(list(row.get("warnings") or ()))
    if wanted != 2026:
        warnings.append(f"Filled on the {wanted} revision of the official Form W-2; check the "
                        f"calendar year printed on the form matches the wages ({wanted}).")
    return values, warnings


def fields_w2(row, form_info, year, employee_fields=None, folder=None, fetch=None):
    """(qualified field name -> text, warnings) for the official Form W-2."""
    wanted = _year(year)
    values, warnings = w2_values(row, form_info, wanted, employee_fields)
    _path, mapping = _resolve_w2(wanted, folder, fetch)
    fields = {}
    for copy in W2_FILLED_COPIES:
        for semantic, qualified in mapping[copy].items():
            text = values.get(semantic, "")
            if text:
                fields[qualified] = text
    return fields, warnings


def w3_values(summary, form_info, year):
    """Semantic box values and warnings for Form W-3 from tax_forms.w3_summary."""
    wanted = _year(year)
    info = _clean_info(form_info)
    if not isinstance(summary, dict) or not isinstance(summary.get("boxes"), dict):
        raise W2FormError("W-3 summary must come from tax_forms.w3_summary.")
    boxes = summary["boxes"]
    missing = [key for key in ("1", "2", "3", "4", "5", "6", "16", "17") if key not in boxes]
    if missing:
        raise W2FormError(f"W-3 summary is missing box(es): {', '.join(missing)}.")
    count = summary.get("form_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise W2FormError("W-3 form count must be a whole number from the saved W-2 rows.")
    values = {"total_forms": str(count), "employer_ein": info["employer_ein"],
              "employer_name": info["employer_name"],
              "employer_address": info["employer_address"]}
    for key, box in (("box1", "1"), ("box2", "2"), ("box3", "3"), ("box4", "4"),
                     ("box5", "5"), ("box6", "6"), ("box16", "16"), ("box17", "17")):
        values[key] = _money_text(_money(boxes[box], f"Box {box}"))
    warnings = [
        "Kind of payer checkboxes (box b) are blank: Aera does not track the payer type; mark "
        "941 or the correct box on the form.",
        "Box 15 state and employer's state ID number are blank: the W-3 summary carries no single "
        "state. Type them on the form if they apply.",
        "Boxes Aera does not track are blank and no checkboxes are marked: "
        + "; ".join(f"{box} {label}" for box, label in W3_UNTRACKED) + ".",
        "Signature area is blank; the employer signs.",
        "Form W-3 is filed with Copy A of the W-2s. A self-printed Copy A is not scannable; "
        "use SSA e-file or official forms for filing.",
    ]
    if wanted != 2026:
        warnings.append(f"Filled on the {wanted} revision of the official Form W-3; check the "
                        f"calendar year printed on the form matches the W-2s ({wanted}).")
    warnings.extend(list(summary.get("warnings") or ()))
    return values, warnings


def fields_w3(summary, form_info, year, folder=None, fetch=None):
    """(qualified field name -> text, warnings) for the official Form W-3."""
    wanted = _year(year)
    values, warnings = w3_values(summary, form_info, wanted)
    _path, mapping = _resolve_w3(wanted, folder, fetch)
    fields = {}
    for semantic, qualified in mapping.items():
        text = values.get(semantic, "")
        if text:
            fields[qualified] = text
    return fields, warnings


def _fill(kind, year, fields, output, folder=None, fetch=None):
    if not isinstance(fields, dict) or not fields:
        raise W2FormError("No field values to fill.")
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as error:
        raise W2FormError("pypdf is required to fill official form PDFs.") from error
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    path, mapping = _resolve_w2(year, folder, fetch) if kind == "w2" else _resolve_w3(year, folder, fetch)
    wanted_names = {}
    if kind == "w2":
        for copy in W2_FILLED_COPIES:
            wanted_names.update({name: f"Copy {copy}" for name in mapping[copy].values()})
    else:
        wanted_names = {name: "Form W-3" for name in mapping.values()}
    for name in fields:
        if name not in wanted_names:
            raise W2FormError(f"Field {name!r} is not a mapped field on the supported official "
                              "form. Nothing was filled.")
    target = Path(output)
    try:
        writer = PdfWriter(clone_from=str(path))
        writer.set_need_appearances_writer(True)
        seen = set()
        for index, page in enumerate(writer.pages):
            widgets = _widgets(page)
            short = {}
            for widget in widgets:
                name = widget["qualified"]
                if name in fields:
                    value = fields[name]
                    if not isinstance(value, str):
                        raise W2FormError(f"Value for {name!r} must be text.")
                    if widget["short"] in short and short[widget["short"]] != value:
                        raise W2FormError(f"Field short name {widget['short']!r} is not unique on "
                                          "a page; cannot fill it safely.")
                    short[widget["short"]] = value
                    seen.add(name)
            if short:
                writer.update_page_form_field_values(writer.pages[index], short,
                                                     auto_regenerate=False)
        missing = set(fields) - seen
        if missing:
            raise W2FormError(f"Field(s) not found on a page of the official form: "
                              f"{', '.join(sorted(missing)[:3])}. Nothing was filled.")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix="aera-form-", suffix=".pdf", dir=str(target.parent))
        os.close(handle)
        temp = Path(temp_name)
        try:
            with temp.open("wb") as stream:
                writer.write(stream)
            readback = PdfReader(str(temp)).get_fields() or {}
            for name, value in fields.items():
                got = readback.get(name) or {}
                actual = str(got.get("/V")) if got.get("/V") is not None else ""
                if actual.lstrip("/") != value:
                    raise W2FormError(f"Field {name!r} did not keep its value in the filled PDF.")
            temp.replace(target)
        finally:
            if temp.exists():
                temp.unlink()
    except W2FormError:
        raise
    except OSError as error:
        raise W2FormError(f"The filled PDF could not be written to {target}: {error}") from None
    return target


def fill_w2_pdf(row, form_info, year, output, *, employee_fields=None, folder=None, fetch=None):
    """Write a filled official Form W-2 PDF to output and return its Path."""
    fields, _warnings = fields_w2(row, form_info, year, employee_fields, folder, fetch)
    return _fill("w2", _year(year), fields, output, folder, fetch)


def fill_w3_pdf(summary, form_info, year, output, *, folder=None, fetch=None):
    """Write a filled official Form W-3 PDF to output and return its Path."""
    fields, _warnings = fields_w3(summary, form_info, year, folder, fetch)
    return _fill("w3", _year(year), fields, output, folder, fetch)
