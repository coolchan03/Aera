"""Fill the official 2026 Form 1096 (Annual Summary and Transmittal of U.S. Information Returns).

Aera does not ship the official PDF. Values are typed at fill time: filer identity, contact,
boxes 1-5, one form type in box 6 and the title in the signature block. Aera does not calculate
transmittal totals from saved 1099 forms here. Signatures and dates are handwritten and stay
blank. Nothing is filed or sent.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera import irs_forms
from aera.irs_forms import IrsFormError

FORM_KEY = "1096"
_P1 = "topmostSubform[0].Page1[0]."
_NA = _P1 + "NameAddress_ReadOrder[0]."
FIELD_MAP = {
    "filer_name": _NA + "f1_1[0]",
    "street_address": _NA + "f1_2[0]",
    "room_suite": _NA + "f1_3[0]",
    "city": _NA + "f1_4[0]",
    "state": _NA + "f1_5[0]",
    "country": _NA + "f1_6[0]",
    "zip": _NA + "f1_7[0]",
    "contact_name": _NA + "f1_8[0]",
    "phone": _NA + "f1_9[0]",
    "email": _NA + "f1_10[0]",
    "fax": _NA + "f1_11[0]",
    "box1_ein": _P1 + "f1_12[0]",
    "box2_ssn": _P1 + "f1_13[0]",
    "box3_total_forms": _P1 + "f1_14[0]",
    "box4_tax_withheld": _P1 + "Box4_ReadOrder[0].f1_15[0]",
    "box5_total_amount": _P1 + "f1_16[0]",
    "title": _P1 + "f1_17[0]",
}
FORM_TYPES = {
    "1099-nec": ("F1099-NEC[0].c1_1[0]", "/23"),
    "1099-misc": ("F1099-MISC[0].c1_1[0]", "/22"),
    "1099-int": ("F1099-INT[0].c1_1[0]", "/17"),
    "1099-div": ("F1099-DIV[0].c1_1[0]", "/15"),
    "1099-r": ("F1099-R[0].c1_1[0]", "/28"),
    "1099-k": ("F1099-K[0].c1_1[0]", "/18"),
    "w-2g": ("FW-2G[0].c1_1[0]", "/1"),
    "1098": ("F1098[0].c1_1[0]", "/3"),
}


class IrsForm1096Error(ValueError):
    """Bad Form 1096 input; nothing was filled."""


def _text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise IrsForm1096Error(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise IrsForm1096Error(f"{label} is required.")
    if len(clean) > limit:
        raise IrsForm1096Error(f"{label} must be at most {limit} characters.")
    return clean


def _money_text(value, label):
    if isinstance(value, bool) or value in (None, ""):
        raise IrsForm1096Error(f"{label} must be a money amount.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise IrsForm1096Error(f"{label} must be a money amount.") from None
    if not number.is_finite() or number < 0:
        raise IrsForm1096Error(f"{label} must be zero or positive.")
    return f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def fields_1096(*, filer_name, street_address="", room_suite="", city="", state="",
                country="", zip="", contact_name="", phone="", email="", fax="",
                ein="", ssn="", total_forms, federal_tax_withheld="0", total_amount="0",
                form_type, title=""):
    """Return (mapping, warnings) for the official 2026 Form 1096."""
    mapping = {}
    text_values = {
        "filer_name": _text(filer_name, "Filer name", 120, True),
        "street_address": _text(street_address, "Street address", 80),
        "room_suite": _text(room_suite, "Room or suite", 40),
        "city": _text(city, "City", 50),
        "state": _text(state, "State", 20),
        "country": _text(country, "Country", 40),
        "zip": _text(zip, "ZIP or postal code", 20),
        "contact_name": _text(contact_name, "Contact name", 80),
        "phone": _text(phone, "Telephone", 30),
        "email": _text(email, "Email", 80),
        "fax": _text(fax, "Fax", 30),
        "box1_ein": _text(ein, "Employer identification number", 20),
        "box2_ssn": _text(ssn, "Social security number", 20),
        "title": _text(title, "Title", 60),
    }
    if not text_values["box1_ein"] and not text_values["box2_ssn"]:
        raise IrsForm1096Error("Enter an EIN or a social security number.")
    if type(total_forms) is bool or not isinstance(total_forms, int) or total_forms <= 0:
        raise IrsForm1096Error("total_forms must be a positive whole number.")
    mapping[FIELD_MAP["box3_total_forms"]] = str(total_forms)
    mapping[FIELD_MAP["box4_tax_withheld"]] = _money_text(federal_tax_withheld,
                                                          "Federal income tax withheld")
    mapping[FIELD_MAP["box5_total_amount"]] = _money_text(total_amount, "Total amount reported")
    for name, text in text_values.items():
        if text:
            mapping[FIELD_MAP[name]] = text
    key = str(form_type).strip().lower()
    if key not in FORM_TYPES:
        raise IrsForm1096Error("form_type must be one of " + ", ".join(sorted(FORM_TYPES)) + ".")
    short, state_value = FORM_TYPES[key]
    mapping[_P1 + short] = state_value
    warnings = ("Box 6 form type is exactly one typed form type. Transmittal totals are typed, "
                "not calculated from saved 1099 forms.",
                "Signatures and dates stay blank; nothing is filed or sent.")
    return mapping, warnings


def fill_1096_pdf(output, *, folder=None, **values):
    """Write a filled copy of the official 2026 Form 1096 to output and return its Path."""
    mapping, _warnings = fields_1096(**values)
    try:
        return irs_forms.fill_form(FORM_KEY, mapping, output, folder=folder)
    except IrsFormError as error:
        raise IrsForm1096Error(str(error)) from None
