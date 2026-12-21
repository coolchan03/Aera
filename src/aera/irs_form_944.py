"""Fill the official 2026 Form 944 (Employer's ANNUAL Federal Tax Return) from saved pay runs.

Aera does not ship the official PDF. Only the 2026 Form 944 is supported. Lines 1-2 and 4a-4e
come from saved pay-run results dated in 2026 (aera.payroll_summary.saved_runs); employer identity
comes from saved form setup. Untracked adjustments, credits and designee sections stay blank with
warnings. Deposits and bank details are optional typed inputs. Signatures and dates are
handwritten and stay blank. Nothing is filed, signed or sent.
"""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera import irs_forms
from aera.irs_forms import IrsFormError
from aera.payroll_summary import PayrollSummaryError, saved_runs
from aera.tax_forms import load_form_info

FORM_KEY = "944"
FORM_YEAR = 2026
CENT = Decimal("0.01")
_P1 = "topmostSubform[0].Page1[0]"
_P2 = "topmostSubform[0].Page2[0]"
_ENTITY = _P1 + ".EntityArea[0]"
FIELD_MAP = {
    "ein_first": _ENTITY + ".EIN_F944[0].f1_1[0]",
    "ein_second": _ENTITY + ".EIN_F944[0].f1_2[0]",
    "name": _ENTITY + ".f1_3[0]",
    "trade_name": _ENTITY + ".f1_4[0]",
    "address": _ENTITY + ".f1_5[0]",
    "city": _ENTITY + ".f1_6[0]",
    "state": _ENTITY + ".f1_7[0]",
    "zip": _ENTITY + ".f1_8[0]",
    "foreign_country": _ENTITY + ".f1_9[0]",
    "foreign_province": _ENTITY + ".f1_10[0]",
    "foreign_postal": _ENTITY + ".f1_11[0]",
    "line1_dollars": _P1 + ".f1_12[0]", "line1_cents": _P1 + ".f1_13[0]",
    "line2_dollars": _P1 + ".f1_14[0]", "line2_cents": _P1 + ".f1_15[0]",
    "line3_no_ss_medicare_wages": _P1 + ".c1_1[0]",
    "line4a_col1_dollars": _P1 + ".f1_16[0]", "line4a_col1_cents": _P1 + ".f1_17[0]",
    "line4a_col2_dollars": _P1 + ".f1_18[0]", "line4a_col2_cents": _P1 + ".f1_19[0]",
    "line4b_col1_dollars": _P1 + ".f1_20[0]", "line4b_col1_cents": _P1 + ".f1_21[0]",
    "line4b_col2_dollars": _P1 + ".f1_22[0]", "line4b_col2_cents": _P1 + ".f1_23[0]",
    "line4c_col1_dollars": _P1 + ".f1_24[0]", "line4c_col1_cents": _P1 + ".f1_25[0]",
    "line4c_col2_dollars": _P1 + ".f1_26[0]", "line4c_col2_cents": _P1 + ".f1_27[0]",
    "line4d_col1_dollars": _P1 + ".f1_28[0]", "line4d_col1_cents": _P1 + ".f1_29[0]",
    "line4d_col2_dollars": _P1 + ".f1_30[0]", "line4d_col2_cents": _P1 + ".f1_31[0]",
    "line4e_dollars": _P1 + ".f1_32[0]", "line4e_cents": _P1 + ".f1_33[0]",
    "line5_dollars": _P1 + ".f1_34[0]", "line5_cents": _P1 + ".f1_35[0]",
    "line6_dollars": _P1 + ".f1_36[0]", "line6_cents": _P1 + ".f1_37[0]",
    "line7_dollars": _P1 + ".f1_38[0]", "line7_cents": _P1 + ".f1_39[0]",
    "line8_dollars": _P1 + ".f1_40[0]", "line8_cents": _P1 + ".f1_41[0]",
    "line9_dollars": _P1 + ".f1_42[0]", "line9_cents": _P1 + ".f1_43[0]",
    "line10_dollars": _P1 + ".f1_44[0]", "line10_cents": _P1 + ".f1_45[0]",
    "line11_dollars": _P1 + ".f1_46[0]", "line11_cents": _P1 + ".f1_47[0]",
    "line12a_dollars": _P1 + ".f1_48[0]", "line12a_cents": _P1 + ".f1_49[0]",
    "line12b_apply_to_next": _P1 + ".c1_2[0]",
    "line12b_send_refund": _P1 + ".c1_2[1]",
    "line12c_routing": _P1 + ".RoutingNo[0].f1_50[0]",
    "line12d_checking": _P1 + ".c1_3[0]",
    "line12d_savings": _P1 + ".c1_3[1]",
    "line12e_account": _P1 + ".AccountNo[0].f1_51[0]",
    "page2_name": _P2 + ".Name_ReadOrder[0].f1_3[0]",
    "page2_ein_first": _P2 + ".EIN_Number[0].f1_1[0]",
    "page2_ein_second": _P2 + ".EIN_Number[0].f1_2[0]",
    "schedule_under_2500": _P2 + ".c2_1[0]",
    "schedule_monthly": _P2 + ".c2_1[1]",
    "line13m_dollars": _P2 + ".f2_25[0]", "line13m_cents": _P2 + ".f2_26[0]",
    "signer_printed_name": _P2 + ".f2_31[0]",
    "signer_title": _P2 + ".f2_32[0]",
    "signer_phone": _P2 + ".f2_33[0]",
}
# Line 13a-13l monthly fields: (quarter object, dollar field, cents field)
_MONTHS = (
    ("FirstQuarter[0].f2_1[0]", "FirstQuarter[0].f2_2[0]"),
    ("FirstQuarter[0].f2_3[0]", "FirstQuarter[0].f2_4[0]"),
    ("FirstQuarter[0].f2_5[0]", "FirstQuarter[0].f2_6[0]"),
    ("SecondQuarter[0].f2_7[0]", "SecondQuarter[0].f2_8[0]"),
    ("SecondQuarter[0].f2_9[0]", "SecondQuarter[0].f2_10[0]"),
    ("SecondQuarter[0].f2_11[0]", "SecondQuarter[0].f2_12[0]"),
    ("ThirdQuarter[0].f2_13[0]", "ThirdQuarter[0].f2_14[0]"),
    ("ThirdQuarter[0].f2_15[0]", "ThirdQuarter[0].f2_16[0]"),
    ("ThirdQuarter[0].f2_17[0]", "ThirdQuarter[0].f2_18[0]"),
    ("FourthQuarter[0].f2_19[0]", "FourthQuarter[0].f2_20[0]"),
    ("FourthQuarter[0].f2_21[0]", "FourthQuarter[0].f2_22[0]"),
    ("FourthQuarter[0].f2_23[0]", "FourthQuarter[0].f2_24[0]"),
)
_ADDRESS = re.compile(r"^(?P<street>[^,]+?),?\s*(?P<city>[^,]*?),?\s*(?P<state>[A-Z]{2})\s+"
                      r"(?P<zip>\d{5}(?:-\d{4})?)$")
_ROUTING = re.compile(r"^\d{9}$")
_ACCOUNT = re.compile(r"^[A-Za-z0-9-]{1,17}$")


class IrsForm944Error(ValueError):
    """Refused with a reason. Nothing was filled."""


def _year(value):
    if isinstance(value, bool):
        raise IrsForm944Error("Year must be a whole number.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise IrsForm944Error("Year must be a whole number.") from None
    if str(value).strip() != str(number) or number != FORM_YEAR:
        raise IrsForm944Error(f"Form 944 filling supports only {FORM_YEAR}.")
    return number


def _money(value, label):
    if isinstance(value, bool) or value in (None, ""):
        raise IrsForm944Error(f"{label} is not a money value.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise IrsForm944Error(f"{label} is not a money value.") from None
    if not number.is_finite() or number < 0:
        raise IrsForm944Error(f"{label} must be zero or positive.")
    return number.quantize(CENT, rounding=ROUND_HALF_UP)


def _put_money(mapping, prefix, amount):
    mapping[FIELD_MAP[prefix + "_dollars"]] = str(int(amount))
    mapping[FIELD_MAP[prefix + "_cents"]] = f"{int((amount * 100) % 100):02d}"


def _dec(result, key):
    value = getattr(result, key, None)
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise IrsForm944Error(f"A saved pay result has an unusable {key} value.")
    return value


def _split_address(address):
    text = (address or "").strip()
    match = _ADDRESS.match(text)
    if not match:
        return text, "", "", ""
    return match.group("street").strip(), match.group("city").strip(), match.group("state"), match.group("zip")


def fields_944(store, year, *, deposits=None, overpayment_choice=None, routing_number=None,
               account_number=None, account_type=None, signer=None):
    """Return (mapping, warnings) for the official 2026 Form 944."""
    _year(year)
    try:
        info = load_form_info(store)
    except Exception as error:
        raise IrsForm944Error(f"Form setup could not be read: {error}") from None
    if not info.get("employer_name") or not info.get("employer_ein"):
        raise IrsForm944Error("Save the employer name and EIN on the Tax forms page first.")
    digits = str(info["employer_ein"]).replace("-", "").strip()
    if len(digits) != 9 or not digits.isdigit():
        raise IrsForm944Error("Employer EIN must have 9 digits, for example 12-3456789.")
    try:
        runs = saved_runs(store)
    except PayrollSummaryError as error:
        raise IrsForm944Error(str(error)) from None
    year_runs = [run for run in runs if run.pay_date.year == FORM_YEAR]
    if not year_runs:
        raise IrsForm944Error(f"No saved pay runs dated in {FORM_YEAR}; nothing was filled.")
    gross = pretax = income_tax = fica_wages = ss_tax = medicare_tax = additional = Decimal("0.00")
    monthly = [Decimal("0.00") for _ in range(12)]
    for run in year_runs:
        for result in run.results:
            gross += _dec(result, "gross")
            pretax += _dec(result, "pretax")
            income_tax += _dec(result, "income_tax")
            fica_wages += _dec(result, "fica_wages")
            ss_tax += _dec(result, "ss_employee") + _dec(result, "ss_employer")
            medicare_tax += _dec(result, "medicare_employee") + _dec(result, "medicare_employer")
            additional += _dec(result, "additional_medicare")
            monthly[run.pay_date.month - 1] += (_dec(result, "income_tax")
                + _dec(result, "ss_employee") + _dec(result, "ss_employer")
                + _dec(result, "medicare_employee") + _dec(result, "medicare_employer")
                + _dec(result, "additional_medicare"))
    gross, pretax = gross.quantize(CENT), pretax.quantize(CENT)
    income_tax, fica_wages = income_tax.quantize(CENT), fica_wages.quantize(CENT)
    ss_tax, medicare_tax = ss_tax.quantize(CENT), medicare_tax.quantize(CENT)
    additional = additional.quantize(CENT)
    monthly = [value.quantize(CENT) for value in monthly]
    wages = gross - pretax
    line5 = income_tax + ss_tax + medicare_tax + additional
    line9 = line5
    mapping = {}
    street, city, state, zip_code = _split_address(info.get("employer_address", ""))
    mapping.update({
        FIELD_MAP["ein_first"]: digits[:2], FIELD_MAP["ein_second"]: digits[2:],
        FIELD_MAP["name"]: info["employer_name"], FIELD_MAP["page2_name"]: info["employer_name"],
        FIELD_MAP["page2_ein_first"]: digits[:2], FIELD_MAP["page2_ein_second"]: digits[2:],
    })
    if info.get("trade_name"):
        mapping[FIELD_MAP["trade_name"]] = str(info["trade_name"])
    if street:
        mapping[FIELD_MAP["address"]] = street
    if city:
        mapping[FIELD_MAP["city"]] = city
        mapping[FIELD_MAP["state"]] = state
        mapping[FIELD_MAP["zip"]] = zip_code
    warnings = []
    if info.get("employer_address", "").strip() and not city:
        warnings.append("The saved employer address is one line and was written in the Address box; "
                        "City, State and ZIP are blank. Check the address.")
    _put_money(mapping, "line1", wages)
    _put_money(mapping, "line2", income_tax)
    if fica_wages == 0 and ss_tax == 0 and medicare_tax == 0 and additional == 0:
        mapping[FIELD_MAP["line3_no_ss_medicare_wages"]] = "/1"
    _put_money(mapping, "line4a_col1", fica_wages)
    _put_money(mapping, "line4a_col2", ss_tax)
    if (fica_wages * Decimal("0.124")).quantize(CENT, rounding=ROUND_HALF_UP) != ss_tax:
        warnings.append("Line 4a column 2 does not equal column 1 x 0.124. Check the annual Social "
                        "Security wage base and rounding before filing.")
    warnings.append("Line 4b (social security tips) is not tracked by payroll and is left blank.")
    _put_money(mapping, "line4c_col1", fica_wages)
    _put_money(mapping, "line4c_col2", medicare_tax)
    if (fica_wages * Decimal("0.029")).quantize(CENT, rounding=ROUND_HALF_UP) != medicare_tax:
        warnings.append("Line 4c column 2 does not equal column 1 x 0.029. Check line 4c.")
    if additional == 0:
        _put_money(mapping, "line4d_col1", Decimal("0.00"))
        _put_money(mapping, "line4d_col2", Decimal("0.00"))
    else:
        _put_money(mapping, "line4d_col2", additional)
        warnings.append("Line 4d column 1 (wages subject to Additional Medicare Tax) is not stored "
                        "by payroll and is blank. Add the wages over the threshold before filing.")
    _put_money(mapping, "line4e", ss_tax + medicare_tax + additional)
    _put_money(mapping, "line5", line5)
    warnings.append("Line 6 adjustments are not tracked and stay blank; line 7 and line 9 equal "
                    "line 5. Line 8 research credit is not tracked and stays blank.")
    _put_money(mapping, "line7", line5)
    _put_money(mapping, "line9", line9)
    paid = None if deposits is None else _money(deposits, "Deposits")
    overpayment = None
    if paid is not None:
        _put_money(mapping, "line10", paid)
        if line9 > paid:
            _put_money(mapping, "line11", line9 - paid)
        elif paid > line9:
            overpayment = paid - line9
            _put_money(mapping, "line12a", overpayment)
    else:
        warnings.append("Line 10 deposits were not given; lines 10-12 are blank.")
    choice = overpayment_choice
    if choice is not None and choice not in ("apply", "refund"):
        raise IrsForm944Error("overpayment_choice must be 'apply' or 'refund'.")
    if choice is not None and not overpayment:
        raise IrsForm944Error("overpayment_choice needs a known overpayment (line 10 more than line 9).")
    if overpayment:
        if choice == "apply":
            mapping[FIELD_MAP["line12b_apply_to_next"]] = "/1"
        elif choice == "refund":
            mapping[FIELD_MAP["line12b_send_refund"]] = "/1"
        else:
            warnings.append("An overpayment exists; box 12b is blank for you to check.")
        bank_parts = (routing_number, account_number, account_type)
        if any(part not in (None, "") for part in bank_parts):
            if choice != "refund":
                raise IrsForm944Error("Bank details need overpayment_choice 'refund'.")
            if not routing_number or not re.match(_ROUTING, str(routing_number)):
                raise IrsForm944Error("routing_number must be 9 digits.")
            if not account_number or not re.match(_ACCOUNT, str(account_number)):
                raise IrsForm944Error("account_number must be 1 to 17 letters, digits or hyphens.")
            if account_type not in ("checking", "savings"):
                raise IrsForm944Error("account_type must be 'checking' or 'savings'.")
            mapping[FIELD_MAP["line12c_routing"]] = str(routing_number)
            mapping[FIELD_MAP["line12e_account"]] = str(account_number)
            mapping[FIELD_MAP["line12d_checking" if account_type == "checking"
                                else "line12d_savings"]] = "/1"
    if line9 < Decimal("2500.00"):
        mapping[FIELD_MAP["schedule_under_2500"]] = "/1"
    else:
        mapping[FIELD_MAP["schedule_monthly"]] = "/1"
        for index, (dollars_field, cents_field) in enumerate(_MONTHS):
            amount = monthly[index]
            mapping[_P2 + "." + dollars_field] = str(int(amount))
            mapping[_P2 + "." + cents_field] = f"{int((amount * 100) % 100):02d}"
        total_monthly = sum(monthly, Decimal("0.00")).quantize(CENT)
        _put_money(mapping, "line13m", total_monthly)
        if total_monthly != line9:
            warnings.append(f"Monthly tax liability (line 13a-13l) adds to {total_monthly:.2f} "
                            f"but line 9 is {line9:.2f}. Check Part 2 before filing.")
        warnings.append("Part 2 monthly liabilities use saved pay dates and include income tax "
                        "withheld plus employee and employer Social Security and Medicare taxes.")
    warnings.append("Part 2 final-date and Part 3/Part 4 designee sections are not tracked and stay blank.")
    if signer is not None:
        if not isinstance(signer, dict) or set(signer) - {"printed_name", "title", "phone"}:
            raise IrsForm944Error("signer must map printed_name, title and phone.")
        for key, label, field in (("printed_name", "Printed name", "signer_printed_name"),
                                  ("title", "Title", "signer_title"),
                                  ("phone", "Phone", "signer_phone")):
            text = signer.get(key)
            if text not in (None, ""):
                if not isinstance(text, str):
                    raise IrsForm944Error(f"{label} must be text.")
                mapping[FIELD_MAP[field]] = text.strip()
    warnings.append("Signature and date are handwritten and stay blank; nothing is filed or sent.")
    return mapping, tuple(warnings)


def fill_944_pdf(store, year, output, *, folder=None, deposits=None, overpayment_choice=None,
                 routing_number=None, account_number=None, account_type=None, signer=None):
    """Write a filled copy of the official 2026 Form 944 to output and return its Path."""
    mapping, _warnings = fields_944(store, year, deposits=deposits,
                                    overpayment_choice=overpayment_choice,
                                    routing_number=routing_number, account_number=account_number,
                                    account_type=account_type, signer=signer)
    try:
        return irs_forms.fill_form(FORM_KEY, mapping, output, folder=folder)
    except IrsFormError as error:
        raise IrsForm944Error(str(error)) from None
