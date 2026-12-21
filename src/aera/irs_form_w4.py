"""Fill the official IRS Form W-4 (2027) with typed employee certificate values.

Aera does not ship the official PDF. Only the 2027 Form W-4 revision is supported. Values are
typed at fill time and are not saved; Aera keeps no W-4 certificate copy. Only Step 1, Step 2
checkbox, Step 3 credits, Step 4a-4c and the exempt checkbox are mapped. Signatures, dates,
employer-only boxes and worksheets are left blank. Nothing is filed or sent.
"""
from decimal import Decimal, InvalidOperation

from aera import irs_forms
from aera.irs_forms import IrsFormError

FORM_KEY = "w4"
_P1 = "topmostSubform[0].Page1[0]."
FIELD_MAP = {
    "first_name_middle_initial": _P1 + "Step1a[0].f1_01[0]",
    "last_name": _P1 + "Step1a[0].f1_02[0]",
    "address": _P1 + "Step1a[0].f1_03[0]",
    "city_state_zip": _P1 + "Step1a[0].f1_04[0]",
    "ssn": _P1 + "f1_05[0]",
    "filing_single": _P1 + "c1_1[0]",
    "filing_married": _P1 + "c1_1[1]",
    "filing_head_of_household": _P1 + "c1_1[2]",
    "multiple_jobs": _P1 + "c1_2[0]",
    "step3a_credit": _P1 + "Step3_ReadOrder[0].f1_06[0]",
    "step3b_credit": _P1 + "f1_07[0]",
    "step3_total": _P1 + "f1_08[0]",
    "step4a_other_income": _P1 + "f1_09[0]",
    "step4b_deductions": _P1 + "f1_10[0]",
    "step4c_extra_withholding": _P1 + "f1_11[0]",
    "exempt": _P1 + "c1_3[0]",
}
BUTTON_VALUES = {
    "filing_single": "/1", "filing_married": "/2", "filing_head_of_household": "/3",
    "multiple_jobs": "/1", "exempt": "/1",
}
_FILING = {
    "single": "filing_single", "mfs": "filing_single", "married_filing_separately": "filing_single",
    "married": "filing_married", "mfj": "filing_married",
    "married_filing_jointly": "filing_married", "qss": "filing_married",
    "qualifying_surviving_spouse": "filing_married", "hoh": "filing_head_of_household",
    "head_of_household": "filing_head_of_household",
}


class IrsFormW4Error(ValueError):
    """Bad W-4 input; nothing was filled."""


def _text(value, label, limit):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise IrsFormW4Error(f"{label} must be text.")
    clean = value.strip()
    if len(clean) > limit:
        raise IrsFormW4Error(f"{label} must be at most {limit} characters.")
    return clean


def _whole_dollars(value, label):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise IrsFormW4Error(f"{label} must be whole dollars.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise IrsFormW4Error(f"{label} must be whole dollars.") from None
    if not number.is_finite() or number < 0 or number != number.to_integral_value():
        raise IrsFormW4Error(f"{label} must be zero or a positive whole dollar amount.")
    return str(int(number))


def fields_w4(*, first_name_middle_initial="", last_name="", address="", city_state_zip="",
              ssn="", filing_status=None, multiple_jobs=False, step3a_credit=None,
              step3b_credit=None, step3_total=None, step4a_other_income=None,
              step4b_deductions=None, step4c_extra_withholding=None, exempt=False):
    """Return (mapping, warnings) for the official 2027 Form W-4. Typed values only."""
    if not isinstance(multiple_jobs, bool) or not isinstance(exempt, bool):
        raise IrsFormW4Error("multiple_jobs and exempt must be true or false.")
    mapping = {}
    values = {
        "first_name_middle_initial": _text(first_name_middle_initial, "First name and middle initial", 60),
        "last_name": _text(last_name, "Last name", 60),
        "address": _text(address, "Address", 120),
        "city_state_zip": _text(city_state_zip, "City, state and ZIP", 120),
        "ssn": _text(ssn, "Social security number", 20),
    }
    for name, text in values.items():
        if text:
            mapping[FIELD_MAP[name]] = text
    if not values["first_name_middle_initial"] or not values["last_name"] or not values["ssn"]:
        raise IrsFormW4Error("First name and middle initial, last name and SSN are required.")
    if filing_status is not None:
        key = str(filing_status).strip().lower()
        if key not in _FILING:
            raise IrsFormW4Error("filing_status must be single, married_filing_jointly, "
                                 "married_filing_separately or head_of_household.")
        chosen = _FILING[key]
        mapping[FIELD_MAP[chosen]] = BUTTON_VALUES[chosen]
    if multiple_jobs:
        mapping[FIELD_MAP["multiple_jobs"]] = BUTTON_VALUES["multiple_jobs"]
    a = _whole_dollars(step3a_credit, "Step 3(a) credit")
    b = _whole_dollars(step3b_credit, "Step 3(b) credit")
    total = _whole_dollars(step3_total, "Step 3 total")
    if total is not None and (a is not None or b is not None):
        computed = Decimal(a or "0") + Decimal(b or "0")
        if Decimal(total) != computed:
            raise IrsFormW4Error("step3_total must equal step3a_credit plus step3b_credit.")
    if total is None and (a is not None or b is not None):
        total = str(int(Decimal(a or "0") + Decimal(b or "0")))
    for name, value in (("step3a_credit", a), ("step3b_credit", b), ("step3_total", total),
                        ("step4a_other_income", _whole_dollars(step4a_other_income, "Step 4(a) other income")),
                        ("step4b_deductions", _whole_dollars(step4b_deductions, "Step 4(b) deductions")),
                        ("step4c_extra_withholding",
                         _whole_dollars(step4c_extra_withholding, "Step 4(c) extra withholding"))):
        if value is not None:
            mapping[FIELD_MAP[name]] = value
    has_step34 = any(value not in (None, "0") for value in
                     (a, b, total, mapping.get(FIELD_MAP["step4a_other_income"]),
                      mapping.get(FIELD_MAP["step4b_deductions"]),
                      mapping.get(FIELD_MAP["step4c_extra_withholding"])))
    if exempt and has_step34:
        raise IrsFormW4Error("exempt cannot be combined with Step 3 or Step 4 amounts.")
    if exempt:
        mapping[FIELD_MAP["exempt"]] = BUTTON_VALUES["exempt"]
    warnings = ("Typed W-4 values are not saved. The employer keeps the signed certificate.",
                "Step 2(b), Step 4(b) worksheet details, signatures and dates stay blank.")
    return mapping, warnings


def fill_w4_pdf(output, *, folder=None, **values):
    """Write a filled copy of the official 2027 Form W-4 to output and return its Path."""
    mapping, _warnings = fields_w4(**values)
    try:
        return irs_forms.fill_form(FORM_KEY, mapping, output, folder=folder)
    except IrsFormError as error:
        raise IrsFormW4Error(str(error)) from None
