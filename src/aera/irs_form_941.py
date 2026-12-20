"""Fill the official 2026 Form 941 (Rev. March 2026) from saved Aera pay runs.

The official PDF is downloaded and cached by aera.irs_forms; Aera does not ship it. Only the
exact revision "Form 941 for 2026: (Rev. March 2026)" is supported (the check lives in
irs_forms.check_form). Every field name in FIELD_MAP was read from that PDF's AcroForm widgets.

Figures come only from saved pay-run results in the requested calendar quarter/year
(aera.payroll_summary.saved_runs) and from saved form setup (aera.tax_forms.load_form_info).
Formulas and assumptions (each assumption also adds a warning):

- Line 1: Aera knows pay dates, not the pay period that includes Mar./June/Sept./Dec. 12. The
  count of distinct employees with saved results in the quarter is filled, with a warning.
- Line 2 = sum(gross) - sum(pretax) for the quarter (same wage rule as W-2 box 1).
- Line 3 = sum(income_tax) for the quarter.
- 5a column 1 = sum(fica_wages); column 2 = sum(ss_employee + ss_employer). A warning is added
  when column 2 is not column 1 x 0.124 (for example annual Social Security wage base effects).
- 5b (tips): not tracked by v1 payroll; left blank with a warning.
- 5c column 1 = sum(fica_wages); column 2 = sum(medicare_employee + medicare_employer). A warning
  is added when column 2 is not column 1 x 0.029.
- 5d column 2 = sum(additional_medicare). The wages subject to Additional Medicare (column 1) are
  not stored: when column 2 is zero both are 0.00; otherwise column 1 is left blank with a
  warning (it is never derived from a rate).
- 5e = 5a + 5b + 5c + 5d column 2. 5f, 7, 8, 9 are not tracked: left blank with a warning.
- Line 6 = line 3 + 5e. Line 10 = line 6 (lines 7-9 blank). Line 11 is not tracked: blank, so
  line 12 = line 10.
- Line 13 (deposits): optional typed input. If absent, lines 13, 14 and 15a are left blank.
  If given: line 14 = max(12 - deposits, 0) or line 15a = max(deposits - 12, 0) (only one).
  Line 15b (apply/refund), 15c routing number, 15d account type and 15e account number are not
  filled.
- Part 2 line 16: optional typed schedule ('under_2500', 'monthly', 'semiweekly') picks the matching
  checkbox. With 'monthly', Month 1/2/3 federal tax liability = by pay-date month sum of
  income_tax + ss_employee + medicare_employee + additional_medicare + ss_employer +
  medicare_employer, and the total must equal line 12 (a warning says so if it does not).
- Part 3 lines 17-18 and Part 4 are not tracked and stay blank.
- Part 5: the form has fillable boxes for printed name, title and daytime phone only. The
  signature and date are handwritten; a provided sign date is accepted but adds a warning.
- Page 3 Form 941-V payment voucher: filled only when a payment amount is given.

Money is written to separate dollars and cents boxes, without commas or currency symbols.
"""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera import irs_forms
from aera.payroll_summary import PayrollSummaryError, quarter_of, saved_runs
from aera.tax_forms import load_form_info

FORM_KEY = "941"
FORM_YEAR = 2026
CENT = Decimal("0.01")

_P1 = "topmostSubform[0].Page1[0]."
_P2 = "topmostSubform[0].Page2[0]."
_P3 = "topmostSubform[0].Page3[0]."

# Semantic name -> full AcroForm field name in f941.pdf (Rev. March 2026).
FIELD_MAP = {
    # Page 1 header (entity)
    "ein_first": _P1 + "Header[0].EntityArea[0].f1_1[0]",
    "ein_second": _P1 + "Header[0].EntityArea[0].f1_2[0]",
    "name": _P1 + "Header[0].EntityArea[0].f1_3[0]",
    "trade_name": _P1 + "Header[0].EntityArea[0].f1_4[0]",
    "address": _P1 + "Header[0].EntityArea[0].f1_5[0]",
    "city": _P1 + "Header[0].EntityArea[0].f1_6[0]",
    "state": _P1 + "Header[0].EntityArea[0].f1_7[0]",
    "zip": _P1 + "Header[0].EntityArea[0].f1_8[0]",
    "foreign_country": _P1 + "Header[0].EntityArea[0].f1_9[0]",
    "foreign_province": _P1 + "Header[0].EntityArea[0].f1_10[0]",
    "foreign_postal": _P1 + "Header[0].EntityArea[0].f1_11[0]",
    "quarter_1": _P1 + "Header[0].ReportForQuarter[0].c1_1[0]",
    "quarter_2": _P1 + "Header[0].ReportForQuarter[0].c1_1[1]",
    "quarter_3": _P1 + "Header[0].ReportForQuarter[0].c1_1[2]",
    "quarter_4": _P1 + "Header[0].ReportForQuarter[0].c1_1[3]",
    # Page 1 Part 1
    "line1": _P1 + "f1_12[0]",
    "line2_dollars": _P1 + "f1_13[0]",
    "line2_cents": _P1 + "f1_14[0]",
    "line3_dollars": _P1 + "f1_15[0]",
    "line3_cents": _P1 + "f1_16[0]",
    "line4_no_fica_wages": _P1 + "c1_3[0]",
    "line5a_col1_dollars": _P1 + "f1_17[0]",
    "line5a_col1_cents": _P1 + "f1_18[0]",
    "line5a_col2_dollars": _P1 + "f1_19[0]",
    "line5a_col2_cents": _P1 + "f1_20[0]",
    "line5b_col1_dollars": _P1 + "f1_21[0]",
    "line5b_col1_cents": _P1 + "f1_22[0]",
    "line5b_col2_dollars": _P1 + "f1_23[0]",
    "line5b_col2_cents": _P1 + "f1_24[0]",
    "line5c_col1_dollars": _P1 + "f1_25[0]",
    "line5c_col1_cents": _P1 + "f1_26[0]",
    "line5c_col2_dollars": _P1 + "f1_27[0]",
    "line5c_col2_cents": _P1 + "f1_28[0]",
    "line5d_col1_dollars": _P1 + "f1_29[0]",
    "line5d_col1_cents": _P1 + "f1_30[0]",
    "line5d_col2_dollars": _P1 + "f1_31[0]",
    "line5d_col2_cents": _P1 + "f1_32[0]",
    "line5e_dollars": _P1 + "f1_33[0]",
    "line5e_cents": _P1 + "f1_34[0]",
    "line5f_dollars": _P1 + "f1_35[0]",
    "line5f_cents": _P1 + "f1_36[0]",
    "line6_dollars": _P1 + "f1_37[0]",
    "line6_cents": _P1 + "f1_38[0]",
    "line7_dollars": _P1 + "f1_39[0]",
    "line7_cents": _P1 + "f1_40[0]",
    "line8_dollars": _P1 + "f1_41[0]",
    "line8_cents": _P1 + "f1_42[0]",
    "line9_dollars": _P1 + "f1_43[0]",
    "line9_cents": _P1 + "f1_44[0]",
    "line10_dollars": _P1 + "f1_45[0]",
    "line10_cents": _P1 + "f1_46[0]",
    "line11_dollars": _P1 + "f1_47[0]",
    "line11_cents": _P1 + "f1_48[0]",
    "line12_dollars": _P1 + "f1_49[0]",
    "line12_cents": _P1 + "f1_50[0]",
    "line13_dollars": _P1 + "f1_51[0]",
    "line13_cents": _P1 + "f1_52[0]",
    "line14_dollars": _P1 + "f1_53[0]",
    "line14_cents": _P1 + "f1_54[0]",
    "line15a_dollars": _P1 + "f1_55[0]",
    "line15a_cents": _P1 + "f1_56[0]",
    "line15b_apply_to_next": _P1 + "c1_4[0]",
    "line15b_send_refund": _P1 + "c1_4[1]",
    "routing_number": _P1 + "RoutingNo[0].f1_57[0]",
    "account_checking": _P1 + "c1_5[0]",
    "account_savings": _P1 + "c1_5[1]",
    "account_number": _P1 + "AccountNo[0].f1_58[0]",
    # Page 2 header
    "page2_name": _P2 + "Name_ReadOrder[0].f1_3[0]",
    "page2_ein_first": _P2 + "EIN_Number[0].f1_1[0]",
    "page2_ein_second": _P2 + "EIN_Number[0].f1_2[0]",
    # Page 2 Part 2
    "schedule_under_2500": _P2 + "c2_1[0]",
    "schedule_monthly": _P2 + "c2_1[1]",
    "schedule_semiweekly": _P2 + "c2_1[2]",
    "month1_dollars": _P2 + "f2_1[0]",
    "month1_cents": _P2 + "f2_2[0]",
    "month2_dollars": _P2 + "f2_3[0]",
    "month2_cents": _P2 + "f2_4[0]",
    "month3_dollars": _P2 + "f2_5[0]",
    "month3_cents": _P2 + "f2_6[0]",
    "part2_total_dollars": _P2 + "f2_7[0]",
    "part2_total_cents": _P2 + "f2_8[0]",
    # Page 2 Part 3 and 4 (not filled by this module)
    "line17_closed": _P2 + "c2_2[0]",
    "line17_final_date": _P2 + "f2_9[0]",
    "line18_seasonal": _P2 + "c2_3[0]",
    "part4_yes": _P2 + "c2_4[0]",
    "part4_designee_name": _P2 + "f2_10[0]",
    "part4_designee_phone": _P2 + "f2_11[0]",
    "part4_pin": _P2 + "f2_12[0]",
    "part4_no": _P2 + "c2_4[1]",
    # Page 2 Part 5 (signature block; signature and date are handwritten)
    "print_name": _P2 + "f2_13[0]",
    "print_title": _P2 + "f2_14[0]",
    "print_phone": _P2 + "f2_15[0]",
    "preparer_self_employed": _P2 + "c2_5[0]",
    "preparer_name": _P2 + "f2_16[0]",
    "preparer_ptin": _P2 + "f2_17[0]",
    "preparer_signature": _P2 + "f2_18[0]",
    "preparer_date": _P2 + "f2_19[0]",
    "preparer_firm": _P2 + "f2_20[0]",
    "preparer_ein": _P2 + "f2_21[0]",
    "preparer_address": _P2 + "f2_22[0]",
    "preparer_city": _P2 + "f2_23[0]",
    "preparer_state": _P2 + "f2_24[0]",
    # Page 3 Form 941-V payment voucher
    "voucher_ein_first": _P3 + "EIN_Number[0].f1_1[0]",
    "voucher_ein_second": _P3 + "EIN_Number[0].f1_2[0]",
    "voucher_amount_dollars": _P3 + "f4_2[0]",
    "voucher_amount_cents": _P3 + "f4_3[0]",
    "voucher_quarter_1": _P3 + "Line3_ReadOrder[0].c4_1[0]",
    "voucher_quarter_2": _P3 + "Line3_ReadOrder[0].c4_1[1]",
    "voucher_quarter_3": _P3 + "Line3_ReadOrder[0].c4_1[2]",
    "voucher_quarter_4": _P3 + "Line3_ReadOrder[0].c4_1[3]",
    "voucher_name": _P3 + "f1_3[0]",
    "voucher_address": _P3 + "f4_5[0]",
    "voucher_city_state_zip": _P3 + "f4_6[0]",
}

UNTRACKED_LINES = ("5b", "5f", "7", "8", "9", "11", "15b", "15c", "15d", "15e", "17", "18", "Part 4",
                   "paid preparer")
SCHEDULES = {"under_2500": "schedule_under_2500", "monthly": "schedule_monthly",
             "semiweekly": "schedule_semiweekly"}
_ADDRESS = re.compile(r"^(?P<street>[^,]+?),\s*(?P<city>[^,]+?)[,\s]+(?P<state>[A-Z]{2})\s+"
                      r"(?P<zip>\d{5}(?:-\d{4})?)$")


class Form941Error(ValueError):
    """Refused with a reason. Nothing was written."""


def _year(value):
    if isinstance(value, bool):
        raise Form941Error("Year must be a whole number.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise Form941Error("Year must be a whole number.") from None
    if str(value).strip() != str(number):
        raise Form941Error("Year must be a whole number.")
    if number != FORM_YEAR:
        raise Form941Error(f"This official Form 941 is for calendar year {FORM_YEAR}. "
                           "A different year needs that year's official form.")
    return number


def _quarter(value):
    if isinstance(value, bool):
        raise Form941Error("Quarter must be 1, 2, 3 or 4.")
    text = str(value).strip().upper()
    if text.startswith("Q"):
        text = text[1:]
    if text not in ("1", "2", "3", "4"):
        raise Form941Error("Quarter must be 1, 2, 3 or 4.")
    return int(text)


def _money(value, label, *, allow_zero=True):
    if isinstance(value, bool):
        raise Form941Error(f"{label} is not a money value.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise Form941Error(f"{label} is not a money value.") from None
    if not number.is_finite():
        raise Form941Error(f"{label} is not a money value.")
    number = number.quantize(CENT, rounding=ROUND_HALF_UP)
    if number < 0 or (not allow_zero and number == 0):
        raise Form941Error(f"{label} must be " + ("zero or more." if allow_zero else "more than zero."))
    return number


def _put_money(mapping, prefix, amount):
    mapping[FIELD_MAP[prefix + "_dollars"]] = str(int(amount))
    mapping[FIELD_MAP[prefix + "_cents"]] = f"{int((amount * 100) % 100):02d}"


def _put_checkbox(mapping, name, state):
    mapping[FIELD_MAP[name]] = state


def _split_address(address):
    text = (address or "").strip()
    match = _ADDRESS.match(text)
    if not match:
        return text, "", "", ""
    return match.group("street").strip(), match.group("city").strip(), match.group("state"), match.group("zip")


def _form_info(store):
    info = load_form_info(store)
    if not info:
        raise Form941Error("Form setup is not saved. Save the employer name, address and EIN on "
                           "the Tax forms page first. Nothing was filled.")
    missing = [label for key, label in (("employer_name", "employer name"), ("employer_ein", "employer EIN"))
               if not info.get(key)]
    if missing:
        raise Form941Error("Form setup is missing the " + " and ".join(missing) + ". Nothing was filled.")
    return info


def _quarter_results(store, year, quarter):
    try:
        runs = saved_runs(store)
    except PayrollSummaryError as error:
        raise Form941Error(str(error)) from None
    wanted = f"Q{quarter}"
    results = []
    for run in runs:
        if run.pay_date.year != year or quarter_of(run.pay_date) != wanted:
            continue
        results.extend(run.results)
    return results


def _clean_signer(signer, warnings):
    if signer is None:
        return {}
    if not isinstance(signer, dict):
        raise Form941Error("Signer must be a mapping of fields.")
    allowed = {"name", "typed_name", "title", "phone", "sign_date", "date"}
    unknown = sorted(set(signer) - allowed)
    if unknown:
        raise Form941Error(f"Unknown signer fields: {', '.join(unknown)}.")
    if "name" in signer and "typed_name" in signer:
        raise Form941Error("Give the printed name once (name or typed_name).")
    out = {}
    for key in ("name", "typed_name", "title", "phone"):
        if key in signer and signer[key] is not None:
            text = signer[key]
            if not isinstance(text, str):
                raise Form941Error(f"Signer {key} must be text.")
            text = text.strip()
            if len(text) > 100:
                raise Form941Error(f"Signer {key} must be at most 100 characters.")
            if text:
                out["name" if key in ("name", "typed_name") else key] = text
    if "sign_date" in signer or "date" in signer:
        date_value = signer.get("sign_date", signer.get("date"))
        if date_value not in (None, ""):
            warnings.append("Form 941 Part 5 has no fillable signature date box; the date is "
                            "handwritten. Sign and date the form before filing.")
    return out


def fields_941(store, year, quarter, *, deposits=None, schedule=None, signer=None, payment=None):
    """Return (mapping, warnings) for the official 2026 Form 941.

    mapping maps full AcroForm field names of f941.pdf to values ('/1' etc for checkboxes).
    Nothing is written and nothing is saved. Raises Form941Error (a ValueError) on bad input.
    """
    wanted_year = _year(year)
    q = _quarter(quarter)
    info = _form_info(store)
    warnings = []
    results = _quarter_results(store, wanted_year, q)
    mapping = {}

    # Header on page 1: EIN split into first 2 digits and remaining 7 digits.
    digits = info["employer_ein"].replace("-", "")
    mapping[FIELD_MAP["ein_first"]] = digits[:2]
    mapping[FIELD_MAP["ein_second"]] = digits[2:]
    mapping[FIELD_MAP["name"]] = info["employer_name"]
    street, city, state, zip_code = _split_address(info.get("employer_address", ""))
    if info.get("employer_address", "").strip() and not city:
        warnings.append("The saved employer address is one line and was written on the Address "
                        "line. The City, State and ZIP boxes are blank; check the address.")
    mapping[FIELD_MAP["address"]] = street
    if city:
        mapping[FIELD_MAP["city"]] = city
        mapping[FIELD_MAP["state"]] = state
        mapping[FIELD_MAP["zip"]] = zip_code
    _put_checkbox(mapping, f"quarter_{q}", f"/{q}")
    mapping[FIELD_MAP["page2_name"]] = info["employer_name"]
    mapping[FIELD_MAP["page2_ein_first"]] = digits[:2]
    mapping[FIELD_MAP["page2_ein_second"]] = digits[2:]

    # Line 1: distinct employees with saved results in the quarter (see module docstring).
    mapping[FIELD_MAP["line1"]] = str(len({r.employee_id for r in results}))
    if results:
        warnings.append("Line 1 shows the number of employees with saved pay results in the "
                        "quarter. Check it against the employees paid in the pay period that "
                        "includes the 12th of the last month of the quarter.")

    gross = sum((r.gross for r in results), Decimal("0.00"))
    pretax = sum((r.pretax for r in results), Decimal("0.00"))
    wages = (gross - pretax).quantize(CENT)
    income_tax = sum((r.income_tax for r in results), Decimal("0.00")).quantize(CENT)
    fica_wages = sum((r.fica_wages for r in results), Decimal("0.00")).quantize(CENT)
    ss_tax = sum((r.ss_employee + r.ss_employer for r in results), Decimal("0.00")).quantize(CENT)
    medicare_tax = sum((r.medicare_employee + r.medicare_employer for r in results),
                       Decimal("0.00")).quantize(CENT)
    additional = sum((r.additional_medicare for r in results), Decimal("0.00")).quantize(CENT)

    _put_money(mapping, "line2", wages)
    _put_money(mapping, "line3", income_tax)
    warnings.append("Line 2 is gross pay minus pretax deductions for the quarter (the W-2 box 1 "
                    "wage rule, assumed to be wages, tips and other compensation for Form 941).")

    # 5a, 5c, 5d
    _put_money(mapping, "line5a_col1", fica_wages)
    _put_money(mapping, "line5a_col2", ss_tax)
    if (fica_wages * Decimal("0.124")).quantize(CENT, rounding=ROUND_HALF_UP) != ss_tax:
        warnings.append("Line 5a column 2 does not equal column 1 x 0.124 (for example because "
                        "of the annual Social Security wage base). Check line 5a against line 5b "
                        "and the instructions before filing.")
    warnings.append("Line 5b (social security tips) is not tracked by this version of payroll "
                    "and is left blank.")
    _put_money(mapping, "line5c_col1", fica_wages)
    _put_money(mapping, "line5c_col2", medicare_tax)
    if (fica_wages * Decimal("0.029")).quantize(CENT, rounding=ROUND_HALF_UP) != medicare_tax:
        warnings.append("Line 5c column 2 does not equal column 1 x 0.029. Check line 5c before "
                        "filing.")
    if additional == 0:
        _put_money(mapping, "line5d_col1", Decimal("0.00"))
        _put_money(mapping, "line5d_col2", Decimal("0.00"))
    else:
        _put_money(mapping, "line5d_col2", additional)
        warnings.append("Line 5d column 1 (wages subject to Additional Medicare Tax) is not stored "
                        "by payroll and is blank. Add the wages over the threshold before filing.")
    line5e = ss_tax + medicare_tax + additional
    _put_money(mapping, "line5e", line5e)
    warnings.append("Lines 5f, 7, 8 and 9 are not tracked by this version and are left blank.")
    line6 = income_tax + line5e
    _put_money(mapping, "line6", line6)
    line10 = line6
    _put_money(mapping, "line10", line10)
    warnings.append("Line 11 (qualified small business payroll tax credit) is not tracked and is "
                    "left blank; line 12 equals line 10.")
    line12 = line10
    _put_money(mapping, "line12", line12)

    if deposits is None:
        warnings.append("Line 13 (deposits) was not given. Lines 13, 14 and 15a are blank.")
    else:
        paid = _money(deposits, "Deposits")
        _put_money(mapping, "line13", paid)
        if line12 > paid:
            _put_money(mapping, "line14", line12 - paid)
        elif paid > line12:
            _put_money(mapping, "line15a", paid - line12)
        else:
            _put_money(mapping, "line14", Decimal("0.00"))
        warnings.append("Line 15b (apply to next return or send a refund), 15c routing number, "
                        "15d account type and 15e account number are not filled.")

    if schedule is None:
        warnings.append("Part 2 line 16 (deposit schedule) was not given and is blank.")
    else:
        if schedule not in SCHEDULES:
            raise Form941Error("Schedule must be under_2500, monthly or semiweekly.")
        _put_checkbox(mapping, SCHEDULES[schedule], "/" + str(list(SCHEDULES).index(schedule) + 1))
        if schedule == "monthly":
            months = [Decimal("0.00"), Decimal("0.00"), Decimal("0.00")]
            for run in _runs_in_quarter(store, wanted_year, q):
                month = run.pay_date.month
                bucket = (month - 1) % 3
                for r in run.results:
                    months[bucket] += (r.income_tax + r.ss_employee + r.medicare_employee
                                       + r.additional_medicare + r.ss_employer + r.medicare_employer)
            months = [m.quantize(CENT) for m in months]
            for index, amount in enumerate(months, start=1):
                _put_money(mapping, f"month{index}", amount)
            total = sum(months, Decimal("0.00"))
            _put_money(mapping, "part2_total", total)
            if total != line12:
                warnings.append("Monthly tax liability (income tax withheld plus employee and "
                                "employer Social Security and Medicare) does not equal line 12. "
                                "Check Part 2 before filing.")
            warnings.append("Part 2 monthly liabilities come from saved pay dates: income tax "
                            "withheld plus employee and employer Social Security and Medicare "
                            "taxes for each month.")

    warnings.append("Part 3 lines 17-18 and Part 4 are not tracked and are left blank.")
    clean_signer = _clean_signer(signer, warnings)
    if "name" in clean_signer:
        mapping[FIELD_MAP["print_name"]] = clean_signer["name"]
    if "title" in clean_signer:
        mapping[FIELD_MAP["print_title"]] = clean_signer["title"]
    if "phone" in clean_signer:
        mapping[FIELD_MAP["print_phone"]] = clean_signer["phone"]
    if not clean_signer:
        warnings.append("Part 5 signature block was not given.")
    warnings.append("The signature and date on Form 941 are handwritten; the paid preparer "
                    "section is not filled.")

    if payment is not None:
        amount = _money(payment, "Payment amount", allow_zero=False)
        mapping[FIELD_MAP["voucher_ein_first"]] = digits[:2]
        mapping[FIELD_MAP["voucher_ein_second"]] = digits[2:]
        _put_money(mapping, "voucher_amount", amount)
        _put_checkbox(mapping, f"voucher_quarter_{q}", f"/{q}")
        mapping[FIELD_MAP["voucher_name"]] = info["employer_name"]
        if city:
            mapping[FIELD_MAP["voucher_address"]] = street
            mapping[FIELD_MAP["voucher_city_state_zip"]] = f"{city}, {state} {zip_code}"
        else:
            mapping[FIELD_MAP["voucher_address"]] = info.get("employer_address", "").strip()
    return mapping, warnings


def _runs_in_quarter(store, year, quarter):
    try:
        runs = saved_runs(store)
    except PayrollSummaryError as error:
        raise Form941Error(str(error)) from None
    wanted = f"Q{quarter}"
    return [run for run in runs if run.pay_date.year == year and quarter_of(run.pay_date) == wanted]


def fill_941_pdf(store, year, quarter, output, *, folder=None, deposits=None, schedule=None,
                 signer=None, payment=None):
    """Write a filled copy of the official 2026 Form 941 to output. Returns the output Path."""
    mapping, _warnings = fields_941(store, year, quarter, deposits=deposits, schedule=schedule,
                                   signer=signer, payment=payment)
    return irs_forms.fill_form(FORM_KEY, mapping, output, folder=folder)
