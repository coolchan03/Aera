"""Fill the official Form W-2c correction PDF with typed previous and corrected values.

Aera does not ship the official PDF. Copies 1, B, C, 2 and D are filled from one set of typed
values. Copy A is left blank: like a self-printed Copy A of Form W-2, it is not scannable and is
not accepted for filing with the SSA. Boxes 9, 12 through 14, 15 through 20, checkboxes in box
13, signatures and dates stay blank. Values are not saved. Nothing is filed or sent.
"""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera import irs_forms
from aera.irs_forms import IrsFormError

FORM_KEY = "w2c"
TOP = "topmostSubform[0]."
COPIES = (("1", "Copy1[0]", "f2", "c2_1"), ("B", "CopyB[0]", "f2", "c2_1"),
          ("C", "CopyC[0]", "f2", "c2_1"), ("2", "Copy2[0]", "f2", "c2_1"),
          ("D", "CopyD[0]", "f2", "c2_1"))
MONEY_BOXES = ("1", "2", "3", "4", "5", "6", "7", "8", "10", "11")
_EIN = re.compile(r"^\d{2}-?\d{7}$")
_YEAR = re.compile(r"^\d{4}$")


class IrsFormW2cError(ValueError):
    """Bad Form W-2c input; nothing was filled."""


def _text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise IrsFormW2cError(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise IrsFormW2cError(f"{label} is required.")
    if len(clean) > limit:
        raise IrsFormW2cError(f"{label} must be at most {limit} characters.")
    return clean


def _money_text(value, label):
    if isinstance(value, bool) or value in (None, ""):
        raise IrsFormW2cError(f"{label} must be a money amount.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise IrsFormW2cError(f"{label} must be a money amount.") from None
    if not number.is_finite() or number < 0:
        raise IrsFormW2cError(f"{label} must be zero or positive.")
    return f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def _copy_field_names(copy_name, prefix, checkbox_prefix):
    base = f"{TOP}{copy_name}."
    f = prefix
    return {
        "employer_name_address": base + f"BoxesA-B_ReadOrder[0].{f}_01[0]",
        "employer_ein": base + f"BoxesA-B_ReadOrder[0].{f}_02[0]",
        "tax_year": base + f"BoxC_ReadOrder[0].{f}_03_Year[0]",
        "form_suffix": base + f"BoxC_ReadOrder[0].{f}_03_Suff[0]",
        "employee_correct_ssn": base + f"{f}_04[0]",
        "corrected_ssn_name": base + f"{checkbox_prefix}[0]",
        "previously_reported_ssn": base + f"{f}_05[0]",
        "previously_reported_name": base + f"{f}_06[0]",
        "employee_first_name": base + f"BoxH_First_ReadOrder[0].{f}_07[0]",
        "employee_last_name": base + f"BoxH_Last_ReadOrder[0].{f}_08[0]",
        "employee_suffix": base + f"{f}_09[0]",
        "employee_address": base + f"BoxI_ReadOrder[0].{f}_10[0]",
        "box1_previous": base + f"Box1_Prev_ReadOrder[0].{f}_11[0]",
        "box1_correct": base + f"Box1_Correct_ReadOrder[0].{f}_12[0]",
        "box2_previous": base + f"Box2_Prev_ReadOrder[0].{f}_13[0]",
        "box2_correct": base + f"{f}_14[0]",
        "box3_previous": base + f"Box3_Prev_ReadOrder[0].{f}_15[0]",
        "box3_correct": base + f"Box3_Correct_ReadOrder[0].{f}_16[0]",
        "box4_previous": base + f"Box4_Prev_ReadOrder[0].{f}_17[0]",
        "box4_correct": base + f"{f}_18[0]",
        "box5_previous": base + f"Box5_Prev_ReadOrder[0].{f}_19[0]",
        "box5_correct": base + f"Box5_Correct_ReadOrder[0].{f}_20[0]",
        "box6_previous": base + f"Box6_Prev_ReadOrder[0].{f}_21[0]",
        "box6_correct": base + f"{f}_22[0]",
        "box7_previous": base + f"Box7_Prev_ReadOrder[0].{f}_23[0]",
        "box7_correct": base + f"Box7_Correct_ReadOrder[0].{f}_24[0]",
        "box8_previous": base + f"Box8_Prev_ReadOrder[0].{f}_25[0]",
        "box8_correct": base + f"{f}_26[0]",
        "box10_previous": base + f"Box10_Prev_ReadOrder[0].{f}_29[0]",
        "box10_correct": base + f"Box10_Correct_ReadOrder[0].{f}_30[0]",
        "box11_previous": base + f"Box11_Prev_ReadOrder[0].{f}_31[0]",
        "box11_correct": base + f"{f}_32[0]",
    }


_COPY_FIELDS = {label: _copy_field_names(name, prefix, checkbox)
                for label, name, prefix, checkbox in COPIES}


def fields_w2c(*, employer_name_address, employer_ein, tax_year, employee_correct_ssn="",
               corrected_ssn_name=False, previously_reported_ssn="",
               previously_reported_name="", employee_first_name="", employee_last_name="",
               employee_suffix="", employee_address="", boxes=None):
    """Return (mapping, warnings) for the official Form W-2c PDF."""
    if not isinstance(corrected_ssn_name, bool):
        raise IrsFormW2cError("corrected_ssn_name must be true or false.")
    header = {
        "employer_name_address": _text(employer_name_address, "Employer name and address", 400, True),
        "employer_ein": _text(employer_ein, "Employer EIN", 20, True),
        "employee_correct_ssn": _text(employee_correct_ssn, "Employee correct SSN", 20),
        "previously_reported_ssn": _text(previously_reported_ssn, "Previously reported SSN", 20),
        "previously_reported_name": _text(previously_reported_name, "Previously reported name", 120),
        "employee_first_name": _text(employee_first_name, "Employee first name", 60),
        "employee_last_name": _text(employee_last_name, "Employee last name", 60),
        "employee_suffix": _text(employee_suffix, "Employee suffix", 10),
        "employee_address": _text(employee_address, "Employee address", 200),
    }
    if not _EIN.match(header["employer_ein"]):
        raise IrsFormW2cError("Employer EIN must have 9 digits, for example 12-3456789.")
    year = str(tax_year).strip()
    if not _YEAR.match(year):
        raise IrsFormW2cError("tax_year must be a four-digit year.")
    if boxes is None:
        boxes = {}
    if not isinstance(boxes, dict):
        raise IrsFormW2cError("boxes must be a mapping of box numbers to previous/correct values.")
    unknown = sorted(set(boxes) - set(MONEY_BOXES))
    if unknown:
        raise IrsFormW2cError(f"Unknown W-2c box numbers: {', '.join(unknown)}.")
    clean_boxes = {}
    for box in MONEY_BOXES:
        if box not in boxes or boxes[box] in (None, {}):
            continue
        entry = boxes[box]
        if not isinstance(entry, dict) or set(entry) - {"previous", "correct"}:
            raise IrsFormW2cError(f"Box {box} must map previous and/or correct values.")
        clean = {}
        for key in ("previous", "correct"):
            if key in entry and entry[key] not in (None, ""):
                clean[key] = _money_text(entry[key], f"Box {box} {key}")
        if clean:
            clean_boxes[box] = clean
    if not clean_boxes:
        raise IrsFormW2cError("Enter at least one box 1-8, 10 or 11 previous or corrected amount.")
    mapping = {}
    for fields in _COPY_FIELDS.values():
        mapping[fields["employer_name_address"]] = header["employer_name_address"]
        mapping[fields["employer_ein"]] = header["employer_ein"]
        mapping[fields["tax_year"]] = year
        for key in ("employee_correct_ssn", "previously_reported_ssn", "previously_reported_name",
                    "employee_first_name", "employee_last_name", "employee_suffix",
                    "employee_address"):
            if header[key]:
                mapping[fields[key]] = header[key]
        if corrected_ssn_name:
            mapping[fields["corrected_ssn_name"]] = "/1"
        for box, values in clean_boxes.items():
            if "previous" in values:
                mapping[fields[f"box{box}_previous"]] = values["previous"]
            if "correct" in values:
                mapping[fields[f"box{box}_correct"]] = values["correct"]
    warnings = ("Copies 1, B, C, 2 and D were filled. Copy A is left blank because a self-printed "
                "Copy A is not scannable and cannot be filed with the SSA; use an official copy "
                "or SSA e-filing for Copy A.",
                "Boxes 9 and 12-20, box 13 checkboxes, signatures and dates stay blank. "
                "Typed values are not saved; nothing is filed or sent.")
    return mapping, warnings


def fill_w2c_pdf(output, *, folder=None, **values):
    """Write a filled copy of the official Form W-2c to output and return its Path."""
    mapping, _warnings = fields_w2c(**values)
    try:
        return irs_forms.fill_form(FORM_KEY, mapping, output, folder=folder)
    except IrsFormError as error:
        raise IrsFormW2cError(str(error)) from None
