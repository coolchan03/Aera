"""Fill the official 2026 Form 940 (Employer's Annual Federal Unemployment (FUTA) Tax Return).

The official PDF is downloaded and cached by aera.irs_forms (not shipped in Git). This module maps
the form's own AcroForm fields to the lines that Aera can support from saved pay-run results and
user-typed inputs. Nothing here is filed, signed or sent. Signature and date boxes on the form are
handwritten (the PDF has no fields for them) and stay blank.

Source of rules (2026, from tax_rules.get_year, never hardcoded here):
- FUTA applies to the first $7,000 paid to each employee during the calendar year after
  subtracting payments exempt from FUTA (futa_wage_base).
- Form 940 (2026) line 8 is line 7 x 0.006 (futa_net_rate). Line 9 adds line 7 x 0.054 if ALL
  taxable FUTA wages were excluded from state unemployment tax (0.054 = futa_gross_rate -
  futa_net_rate). Line 10 is the typed worksheet amount for SOME excluded wages or late state
  payments. Line 11 is the Schedule A credit reduction total (2026: California only).
- The saved pay runs (aera.payroll_v1) compute FUTA on fica_wages = gross - pretax (pretax
  deductions are treated as Section 125-type and exempt from FUTA), capped per employee at the
  wage base, at the net rate 0.6%.

Line formulas used here (all amounts quantized to cents, ROUND_HALF_UP):
- Line 3 total payments = sum(gross) for all saved pay runs dated in the year.
- Line 4 payments exempt from FUTA = sum(pretax) for those runs (see warning: the 4a-4e category
  boxes are not tracked and stay blank).
- Line 5 payments over $7,000 = sum over employees of max(annual fica_wages - wage base, 0).
- Line 6 = line 4 + line 5. Line 7 = line 3 - line 6 (equal to sum of min(annual fica_wages,
  wage base) per employee; a warning is added if the two differ).
- Line 8 = line 7 x futa_net_rate. It is compared with the sum of saved futa_employer; a warning
  names any difference (per-paycheck rounding or prior FUTA wages typed on the pay runs).
- Line 9 = line 7 x (futa_gross_rate - futa_net_rate) only when state_inputs['all_excluded'] is
  True. Line 10 = typed state_inputs['line_10']. Line 11 = typed
  state_inputs['credit_reduction_amount'] (requires credit_reduction True). If credit reduction is
  indicated without an amount, line 11 and line 12 stay blank with a warning.
- Line 12 = line 8 + lines 9, 10 and 11 that apply.
- Line 13 = typed deposits. Line 14 balance due or line 15a overpayment = line 12 compared with
  line 13 (only when deposits is typed).
- Part 5 lines 16a-16d and 17 = sum of saved futa_employer by calendar quarter of the pay date,
  filled only when line 12 is known, is more than $500 and equals the sum of those quarters;
  otherwise Part 5 is left blank with a warning.
- Part 7 printed name, title and phone and Part 6 designee fields are typed at fill time (signer
  argument) and are not saved. The signature, date, paid preparer section and aggregate filer
  boxes are not filled.
"""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera import irs_forms
from aera.irs_forms import IrsFormError
from aera.payroll_summary import PayrollSummaryError, quarter_of, saved_runs
from aera.tax_forms import TaxFormError, load_form_info
from aera.tax_rules import MISSING, TaxRulesError, get_year

CENT = Decimal("0.01")
SUPPORTED_YEAR = 2026
_P1 = "topmostSubform[0].Page1[0]"
_P2 = "topmostSubform[0].Page2[0]"
_ENTITY = f"{_P1}.EntityArea[0]"

# Semantic name -> full AcroForm field name in the official 2026 Form 940 PDF (f940.pdf).
FIELD_MAP = {
    # Page 1 header
    "ein_part1": f"{_ENTITY}.f1_1[0]",
    "ein_part2": f"{_ENTITY}.f1_2[0]",
    "name": f"{_ENTITY}.f1_3[0]",
    "trade_name": f"{_ENTITY}.f1_4[0]",
    "address": f"{_ENTITY}.f1_5[0]",
    "city": f"{_ENTITY}.f1_6[0]",
    "state": f"{_ENTITY}.f1_7[0]",
    "zip": f"{_ENTITY}.f1_8[0]",
    "foreign_country": f"{_ENTITY}.f1_9[0]",
    "foreign_province": f"{_ENTITY}.f1_10[0]",
    "foreign_postal": f"{_ENTITY}.f1_11[0]",
    # Type of return checkboxes
    "type_amended": f"{_P1}.TypeReturn[0].c1_1[0]",
    "type_successor": f"{_P1}.TypeReturn[0].c1_2[0]",
    "type_no_payments": f"{_P1}.TypeReturn[0].c1_3[0]",
    "type_final": f"{_P1}.TypeReturn[0].c1_4[0]",
    # Aggregate return filer checkboxes
    "filer_3504": f"{_P1}.AggregateReturn[0].c1_5[0]",
    "filer_cpeo": f"{_P1}.AggregateReturn[0].c1_5[1]",
    "filer_other": f"{_P1}.AggregateReturn[0].c1_5[2]",
    # Part 1
    "line_1a_first": f"{_P1}.f1_12[0]",
    "line_1a_second": f"{_P1}.f1_13[0]",
    "line_1b": f"{_P1}.c1_6[0]",
    "line_2": f"{_P1}.c1_7[0]",
    # Part 2
    "line_3_dollars": f"{_P1}.f1_14[0]",
    "line_3_cents": f"{_P1}.f1_15[0]",
    "line_4_dollars": f"{_P1}.f1_16[0]",
    "line_4_cents": f"{_P1}.f1_17[0]",
    "line_4a": f"{_P1}.Checkboxes4a-b[0].c1_8[0]",
    "line_4b": f"{_P1}.Checkboxes4a-b[0].c1_9[0]",
    "line_4c": f"{_P1}.Checkboxes4c-d[0].c1_10[0]",
    "line_4d": f"{_P1}.Checkboxes4c-d[0].c1_11[0]",
    "line_4e": f"{_P1}.c1_12[0]",
    "line_5_dollars": f"{_P1}.f1_18[0]",
    "line_5_cents": f"{_P1}.f1_19[0]",
    "line_6_dollars": f"{_P1}.f1_20[0]",
    "line_6_cents": f"{_P1}.f1_21[0]",
    "line_7_dollars": f"{_P1}.f1_22[0]",
    "line_7_cents": f"{_P1}.f1_23[0]",
    "line_8_dollars": f"{_P1}.f1_24[0]",
    "line_8_cents": f"{_P1}.f1_25[0]",
    # Part 3
    "line_9_dollars": f"{_P1}.f1_26[0]",
    "line_9_cents": f"{_P1}.f1_27[0]",
    "line_10_dollars": f"{_P1}.f1_28[0]",
    "line_10_cents": f"{_P1}.f1_29[0]",
    "line_11_dollars": f"{_P1}.f1_30[0]",
    "line_11_cents": f"{_P1}.f1_31[0]",
    # Part 4
    "line_12_dollars": f"{_P1}.f1_32[0]",
    "line_12_cents": f"{_P1}.f1_33[0]",
    "line_13_dollars": f"{_P1}.f1_34[0]",
    "line_13_cents": f"{_P1}.f1_35[0]",
    "line_14_dollars": f"{_P1}.f1_36[0]",
    "line_14_cents": f"{_P1}.f1_37[0]",
    "line_15a_dollars": f"{_P1}.f1_38[0]",
    "line_15a_cents": f"{_P1}.f1_39[0]",
    "line_15b_apply": f"{_P1}.c1_13[0]",
    "line_15b_refund": f"{_P1}.c1_13[1]",
    "line_15c_routing": f"{_P1}.RoutingNo[0].f1_40[0]",
    "line_15d_checking": f"{_P1}.c1_14[0]",
    "line_15d_savings": f"{_P1}.c1_14[1]",
    "line_15e_account": f"{_P1}.AccountNo[0].f1_41[0]",
    # Page 2 header
    "page2_name": f"{_P2}.f2_1[0]",
    "page2_ein_part1": f"{_P2}.f2_2[0]",
    "page2_ein_part2": f"{_P2}.f2_3[0]",
    # Part 5
    "line_16a_dollars": f"{_P2}.f2_4[0]",
    "line_16a_cents": f"{_P2}.f2_5[0]",
    "line_16b_dollars": f"{_P2}.f2_6[0]",
    "line_16b_cents": f"{_P2}.f2_7[0]",
    "line_16c_dollars": f"{_P2}.f2_8[0]",
    "line_16c_cents": f"{_P2}.f2_9[0]",
    "line_16d_dollars": f"{_P2}.f2_10[0]",
    "line_16d_cents": f"{_P2}.f2_11[0]",
    "line_17_dollars": f"{_P2}.f2_12[0]",
    "line_17_cents": f"{_P2}.f2_13[0]",
    # Part 6
    "designee_yes": f"{_P2}.c2_1[0]",
    "designee_name": f"{_P2}.f2_14[0]",
    "designee_phone": f"{_P2}.f2_15[0]",
    "designee_pin": f"{_P2}.f2_16[0]",
    "designee_no": f"{_P2}.c2_1[1]",
    # Part 7 (signature and date have no PDF fields; they are handwritten)
    "signer_printed_name": f"{_P2}.f2_17[0]",
    "signer_title": f"{_P2}.f2_18[0]",
    "signer_phone": f"{_P2}.f2_19[0]",
    # Paid Preparer Use Only (not filled by Aera)
    "preparer_self_employed": f"{_P2}.c2_2[0]",
    "preparer_name": f"{_P2}.f2_20[0]",
    "preparer_ptin": f"{_P2}.f2_21[0]",
    "preparer_firm": f"{_P2}.f2_22[0]",
    "preparer_ein": f"{_P2}.f2_23[0]",
    "preparer_address": f"{_P2}.f2_24[0]",
    "preparer_phone": f"{_P2}.f2_25[0]",
    "preparer_city": f"{_P2}.f2_26[0]",
    "preparer_state": f"{_P2}.f2_27[0]",
    "preparer_zip": f"{_P2}.f2_28[0]",
}

# Checkbox export values from the official PDF's /_States_ arrays.
BUTTON_VALUES = {
    "type_amended": "/Report1", "type_successor": "/Report2",
    "type_no_payments": "/Report3", "type_final": "/Report4",
    "filer_3504": "/1", "filer_cpeo": "/2", "filer_other": "/3",
    "line_1b": "/1", "line_2": "/1",
    "line_4a": "/1", "line_4b": "/1", "line_4c": "/1", "line_4d": "/1", "line_4e": "/1",
    "line_15b_apply": "/1", "line_15b_refund": "/2",
    "line_15d_checking": "/1", "line_15d_savings": "/2",
    "designee_yes": "/1", "designee_no": "/2",
    "preparer_self_employed": "/1",
}

_TYPE_RETURN = {"amended": "type_amended", "successor": "type_successor",
                "no_payments": "type_no_payments", "final": "type_final"}
_STATE_INPUT_KEYS = {"single_state", "multi_state", "credit_reduction", "credit_reduction_amount",
                     "all_excluded", "line_10", "return_type", "overpayment_choice",
                     "routing_number", "account_number", "account_type"}
_SIGNER_KEYS = {"printed_name", "title", "phone", "designee_yes", "designee_name",
                "designee_phone", "designee_pin"}
_STATE = re.compile(r"^[A-Z]{2}$")
_ROUTING = re.compile(r"^\d{9}$")
_PIN = re.compile(r"^\d{5}$")
_ACCOUNT = re.compile(r"^[A-Za-z0-9-]{1,17}$")


class IrsForm940Error(ValueError):
    """Refused with a reason. Nothing was filled when this is raised."""


def _q(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _money(value, label):
    if isinstance(value, bool) or value is None:
        raise IrsForm940Error(f"{label} must be a money amount.")
    text = str(value).strip()
    if not text:
        raise IrsForm940Error(f"{label} must be a money amount.")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise IrsForm940Error(f"{label} must be a money amount.") from None
    if not number.is_finite() or number < 0:
        raise IrsForm940Error(f"{label} must be zero or positive.")
    return _q(number)


def _text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise IrsForm940Error(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise IrsForm940Error(f"{label} is required.")
    if len(clean) > limit:
        raise IrsForm940Error(f"{label} must be at most {limit} characters.")
    return clean


def _bool(value, label):
    if value is None:
        return False
    if not isinstance(value, bool):
        raise IrsForm940Error(f"{label} must be true or false.")
    return value


def _put(mapping, semantic, value):
    if value is None or value == "":
        return
    mapping[FIELD_MAP[semantic]] = str(value)


def _put_amount(mapping, prefix, amount):
    if amount is None:
        return
    amount = _q(amount)
    cents_total = int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))
    mapping[FIELD_MAP[f"{prefix}_dollars"]] = str(cents_total // 100)
    mapping[FIELD_MAP[f"{prefix}_cents"]] = f"{cents_total % 100:02d}"


def _put_check(mapping, semantic, checked):
    if checked:
        mapping[FIELD_MAP[semantic]] = BUTTON_VALUES[semantic]


def _split_ein(ein):
    digits = str(ein).replace("-", "").replace(" ", "")
    if len(digits) != 9 or not digits.isdigit():
        raise IrsForm940Error("Employer EIN must have 9 digits, for example 12-3456789.")
    return digits[:2], digits[2:]


def _run_dec(result, key):
    value = getattr(result, key, None)
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise IrsForm940Error(f"A saved pay result has an unusable {key} value.")
    return _q(value)


def _validate_state_inputs(state_inputs):
    if state_inputs is None:
        state_inputs = {}
    if not isinstance(state_inputs, dict):
        raise IrsForm940Error("State inputs must be a mapping.")
    unknown = sorted(set(state_inputs) - _STATE_INPUT_KEYS)
    if unknown:
        raise IrsForm940Error(f"State inputs have unknown keys: {', '.join(unknown)}.")
    clean = {}
    single = state_inputs.get("single_state")
    if single is not None:
        if not isinstance(single, str) or not _STATE.match(single.strip().upper()):
            raise IrsForm940Error("single_state must be a two-letter state code, for example TX.")
        clean["single_state"] = single.strip().upper()
    multi = _bool(state_inputs.get("multi_state"), "multi_state")
    if clean.get("single_state") and multi:
        raise IrsForm940Error("Enter single_state or multi_state, not both.")
    clean["multi_state"] = multi
    credit = _bool(state_inputs.get("credit_reduction"), "credit_reduction")
    clean["credit_reduction"] = credit
    amount = state_inputs.get("credit_reduction_amount")
    if amount is not None:
        amount = _money(amount, "credit_reduction_amount")
        if not credit:
            raise IrsForm940Error("credit_reduction_amount needs credit_reduction true.")
    clean["credit_reduction_amount"] = amount
    all_excluded = _bool(state_inputs.get("all_excluded"), "all_excluded")
    clean["all_excluded"] = all_excluded
    line_10 = state_inputs.get("line_10")
    if line_10 is not None:
        line_10 = _money(line_10, "line_10")
    clean["line_10"] = line_10
    if all_excluded and line_10 is not None:
        raise IrsForm940Error("Enter all_excluded (line 9) or line_10 (line 10), not both.")
    if all_excluded and (credit or amount is not None):
        raise IrsForm940Error("When all_excluded is true, Form 940 goes from line 9 to line 12; "
                              "credit reduction lines do not apply.")
    return_type = state_inputs.get("return_type", ())
    if return_type is None:
        return_type = ()
    if isinstance(return_type, str) or not isinstance(return_type, (list, tuple, set, frozenset)):
        raise IrsForm940Error("return_type must be a list of amended, successor, no_payments or final.")
    chosen = []
    for item in return_type:
        if item not in _TYPE_RETURN:
            raise IrsForm940Error("return_type may contain only amended, successor, no_payments or final.")
        if item in chosen:
            raise IrsForm940Error(f"return_type repeats {item!r}.")
        chosen.append(item)
    clean["return_type"] = tuple(chosen)
    choice = state_inputs.get("overpayment_choice")
    if choice is not None and choice not in ("apply", "refund"):
        raise IrsForm940Error("overpayment_choice must be 'apply' or 'refund'.")
    clean["overpayment_choice"] = choice
    routing = state_inputs.get("routing_number")
    if routing is not None:
        if not isinstance(routing, str) or not _ROUTING.match(routing.strip()):
            raise IrsForm940Error("routing_number must be 9 digits.")
        routing = routing.strip()
    clean["routing_number"] = routing
    account = state_inputs.get("account_number")
    if account is not None:
        if not isinstance(account, str) or not _ACCOUNT.match(account.strip()):
            raise IrsForm940Error("account_number must be 1 to 17 letters, digits or hyphens.")
        account = account.strip()
    clean["account_number"] = account
    account_type = state_inputs.get("account_type")
    if account_type is not None and account_type not in ("checking", "savings"):
        raise IrsForm940Error("account_type must be 'checking' or 'savings'.")
    clean["account_type"] = account_type
    bank = (routing, account, account_type)
    if any(part is not None for part in bank) and not all(part is not None for part in bank):
        raise IrsForm940Error("Give routing_number, account_number and account_type together.")
    if any(part is not None for part in bank) and choice != "refund":
        raise IrsForm940Error("Bank details need overpayment_choice 'refund'.")
    return clean


def _validate_signer(signer):
    if signer is None:
        signer = {}
    if not isinstance(signer, dict):
        raise IrsForm940Error("Signer fields must be a mapping.")
    unknown = sorted(set(signer) - _SIGNER_KEYS)
    if unknown:
        raise IrsForm940Error(f"Signer fields have unknown keys: {', '.join(unknown)}.")
    clean = {
        "printed_name": _text(signer.get("printed_name"), "Printed name", 60),
        "title": _text(signer.get("title"), "Title", 60),
        "phone": _text(signer.get("phone"), "Phone", 40),
        "designee_name": _text(signer.get("designee_name"), "Designee name", 60),
        "designee_phone": _text(signer.get("designee_phone"), "Designee phone", 40),
    }
    yes = signer.get("designee_yes")
    if yes is not None and not isinstance(yes, bool):
        raise IrsForm940Error("designee_yes must be true or false.")
    clean["designee_yes"] = yes
    if yes is True and not clean["designee_name"]:
        raise IrsForm940Error("designee_name is required when designee_yes is true.")
    if yes is False and (clean["designee_name"] or clean["designee_phone"] or signer.get("designee_pin")):
        raise IrsForm940Error("Designee details were given with designee_yes false.")
    pin = signer.get("designee_pin")
    if pin is not None:
        if yes is not True:
            raise IrsForm940Error("designee_pin needs designee_yes true.")
        if not isinstance(pin, str) or not _PIN.match(pin.strip()):
            raise IrsForm940Error("designee_pin must be 5 digits.")
        pin = pin.strip()
    clean["designee_pin"] = pin
    return clean


def fields_940(store, year, *, deposits=None, state_inputs=None, signer=None):
    """Return (mapping of full PDF field names to values, warnings tuple) for Form 940.

    Figures come only from saved pay runs dated in the calendar year and from typed inputs.
    Raises IrsForm940Error on bad input or missing employer setup; no partial result is built.
    """
    if isinstance(year, bool) or not isinstance(year, int) or year != SUPPORTED_YEAR:
        raise IrsForm940Error(f"Form 940 filling supports only {SUPPORTED_YEAR} (the sourced form "
                              "and tax table for this version).")
    try:
        table = get_year(year)
    except TaxRulesError as error:
        raise IrsForm940Error(str(error)) from None
    wage_base = getattr(table, "futa_wage_base", MISSING)
    net_rate = getattr(table, "futa_net_rate", MISSING)
    gross_rate = getattr(table, "futa_gross_rate", MISSING)
    for label, value in (("futa_wage_base", wage_base), ("futa_net_rate", net_rate),
                         ("futa_gross_rate", gross_rate)):
        if value is MISSING or not isinstance(value, Decimal) or not value.is_finite():
            raise IrsForm940Error(f"The sourced 2026 tax table has no usable {label}.")
    wage_base = _q(wage_base)
    deposits = None if deposits is None else _money(deposits, "deposits")
    state = _validate_state_inputs(state_inputs)
    signer = _validate_signer(signer)
    try:
        info = load_form_info(store)
    except TaxFormError as error:
        raise IrsForm940Error(str(error)) from None
    if not info.get("employer_name") or not info.get("employer_ein"):
        raise IrsForm940Error("Save the employer form setup (name and EIN) on the Tax forms page "
                              "before filling Form 940.")
    ein_part1, ein_part2 = _split_ein(info["employer_ein"])
    try:
        runs = saved_runs(store)
    except PayrollSummaryError as error:
        raise IrsForm940Error(f"Saved pay runs could not be read: {error}") from None
    year_runs = [run for run in runs if run.pay_date.year == year]
    if not year_runs:
        raise IrsForm940Error(f"No saved pay runs dated in {year}; nothing was filled.")

    warnings = []
    employees = {}
    total_gross = Decimal("0.00")
    total_pretax = Decimal("0.00")
    total_saved_futa = Decimal("0.00")
    quarter_futa = {"Q1": Decimal("0.00"), "Q2": Decimal("0.00"),
                    "Q3": Decimal("0.00"), "Q4": Decimal("0.00")}
    for run in year_runs:
        quarter = quarter_of(run.pay_date)
        for result in run.results:
            bucket = employees.setdefault(result.employee_id, {"fica_wages": Decimal("0.00")})
            gross = _run_dec(result, "gross")
            pretax = _run_dec(result, "pretax")
            fica = _run_dec(result, "fica_wages")
            futa = _run_dec(result, "futa_employer")
            total_gross += gross
            total_pretax += pretax
            total_saved_futa += futa
            quarter_futa[quarter] += futa
            bucket["fica_wages"] += fica
    total_gross, total_pretax = _q(total_gross), _q(total_pretax)
    total_saved_futa = _q(total_saved_futa)
    quarter_futa = {key: _q(value) for key, value in quarter_futa.items()}

    excess = Decimal("0.00")
    taxable_from_employees = Decimal("0.00")
    for bucket in employees.values():
        fica = _q(bucket["fica_wages"])
        excess += max(Decimal("0.00"), fica - wage_base)
        taxable_from_employees += min(fica, wage_base)
    excess, taxable_from_employees = _q(excess), _q(taxable_from_employees)
    line_3 = total_gross
    line_4 = total_pretax
    line_5 = excess
    line_6 = _q(line_4 + line_5)
    line_7 = _q(line_3 - line_6)
    if line_7 != taxable_from_employees or line_7 < 0:
        warnings.append(
            f"Line 7 from lines 3-6 is {line_7:.2f} but the per-employee cap sum is "
            f"{taxable_from_employees:.2f}. Check the saved pay-run wages before filing.")
    line_8 = _q(line_7 * net_rate)
    if line_8 != total_saved_futa:
        warnings.append(
            f"Line 8 (line 7 x {net_rate}) is {line_8:.2f} but the saved pay runs hold "
            f"{total_saved_futa:.2f} in FUTA tax (difference {line_8 - total_saved_futa:.2f}). "
            "Check rounding and any prior FUTA wages typed on the pay runs.")

    mapping = {}
    # Entity header on both pages.
    _put(mapping, "ein_part1", ein_part1)
    _put(mapping, "ein_part2", ein_part2)
    _put(mapping, "name", info["employer_name"])
    _put(mapping, "page2_ein_part1", ein_part1)
    _put(mapping, "page2_ein_part2", ein_part2)
    _put(mapping, "page2_name", info["employer_name"])
    if info.get("employer_address"):
        _put(mapping, "address", info["employer_address"])
        warnings.append("The saved employer address is one block of text; it is written in the "
                        "street address box. Move city, state and ZIP to their boxes if needed.")
    for item in state["return_type"]:
        _put_check(mapping, _TYPE_RETURN[item], True)
    warnings.append("Aggregate return filer boxes and paid preparer fields are not filled by Aera.")

    # Part 1.
    if state.get("single_state"):
        _put(mapping, "line_1a_first", state["single_state"][0])
        _put(mapping, "line_1a_second", state["single_state"][1])
    _put_check(mapping, "line_1b", state["multi_state"])
    _put_check(mapping, "line_2", state["credit_reduction"])

    # Part 2 and lines 3-8.
    _put_amount(mapping, "line_3", line_3)
    _put_amount(mapping, "line_4", line_4)
    _put_amount(mapping, "line_5", line_5)
    _put_amount(mapping, "line_6", line_6)
    _put_amount(mapping, "line_7", line_7)
    _put_amount(mapping, "line_8", line_8)
    warnings.append("Line 4 includes the saved pretax deductions. Aera does not track which "
                    "exemption category applies; check boxes 4a to 4e yourself.")

    # Part 3.
    line_9 = None
    line_11 = state.get("credit_reduction_amount")
    unknown_11 = bool(state["credit_reduction"] and line_11 is None)
    if state["all_excluded"]:
        line_9 = _q(line_7 * (gross_rate - net_rate))
        _put_amount(mapping, "line_9", line_9)
        warnings.append(f"Line 9 uses line 7 x {gross_rate - net_rate} (gross FUTA rate minus "
                        "net rate) because all taxable FUTA wages were excluded from state "
                        "unemployment tax. Check this against the instructions.")
    line_10 = state.get("line_10")
    if line_10 is not None:
        _put_amount(mapping, "line_10", line_10)
        warnings.append("Line 10 was typed by you. Aera does not complete the worksheet in the "
                        "instructions.")
    if line_11 is not None:
        _put_amount(mapping, "line_11", line_11)
        warnings.append("Line 11 was typed by you. Aera does not complete Schedule A (Form 940).")
    if unknown_11:
        warnings.append("Credit reduction is checked but no Schedule A amount was typed; line 11 "
                        "and line 12 are left blank until you type credit_reduction_amount.")

    # Part 4.
    line_12 = None
    if not unknown_11:
        line_12 = _q(line_8 + (line_9 or Decimal("0.00")) + (line_10 or Decimal("0.00"))
                     + (line_11 or Decimal("0.00")))
        _put_amount(mapping, "line_12", line_12)
    line_14 = overpayment = None
    if deposits is not None:
        _put_amount(mapping, "line_13", deposits)
        if line_12 is None:
            warnings.append("Line 12 is not known, so lines 14 and 15a are left blank.")
        elif line_12 > deposits:
            line_14 = _q(line_12 - deposits)
            _put_amount(mapping, "line_14", line_14)
        elif deposits > line_12:
            overpayment = _q(deposits - line_12)
            _put_amount(mapping, "line_15a", overpayment)
    else:
        warnings.append("Line 13 (FUTA tax deposited) was not given, so lines 14 and 15a are "
                        "left blank.")

    choice = state.get("overpayment_choice")
    if choice is not None:
        if not overpayment or overpayment <= 0:
            raise IrsForm940Error("overpayment_choice needs a known overpayment (line 13 more "
                                  "than line 12); adjust deposits or remove the choice.")
        if choice == "apply":
            _put_check(mapping, "line_15b_apply", True)
        else:
            _put_check(mapping, "line_15b_refund", True)
        if state.get("routing_number"):
            _put(mapping, "line_15c_routing", state["routing_number"])
            _put(mapping, "line_15e_account", state["account_number"])
            if state["account_type"] == "checking":
                _put_check(mapping, "line_15d_checking", True)
            else:
                _put_check(mapping, "line_15d_savings", True)
    elif overpayment:
        warnings.append("An overpayment exists; box 15b (apply to next return or send a refund) "
                        "is left blank for you to check.")

    # Part 5: quarterly FUTA liability.
    quarter_sum = _q(sum(quarter_futa.values(), Decimal("0.00")))
    if line_12 is None:
        warnings.append("Part 5 is left blank because line 12 is not known.")
    elif line_12 <= Decimal("500.00"):
        pass
    elif line_12 != quarter_sum:
        warnings.append(
            f"Line 12 is {line_12:.2f} but the saved quarterly FUTA tax adds up to "
            f"{quarter_sum:.2f}. Part 5 is left blank; complete it from the instructions.")
    else:
        for key, prefix in (("Q1", "line_16a"), ("Q2", "line_16b"), ("Q3", "line_16c"),
                            ("Q4", "line_16d")):
            if quarter_futa[key] > 0:
                _put_amount(mapping, prefix, quarter_futa[key])
        _put_amount(mapping, "line_17", quarter_sum)

    # Part 6 and printed signer fields (signature and date are handwritten).
    _put(mapping, "signer_printed_name", signer["printed_name"])
    _put(mapping, "signer_title", signer["title"])
    _put(mapping, "signer_phone", signer["phone"])
    if signer["designee_yes"] is True:
        _put_check(mapping, "designee_yes", True)
        _put(mapping, "designee_name", signer["designee_name"])
        _put(mapping, "designee_phone", signer["designee_phone"])
        _put(mapping, "designee_pin", signer["designee_pin"])
    elif signer["designee_yes"] is False:
        _put_check(mapping, "designee_no", True)
    warnings.append("The Part 7 signature and date are not filled (hand sign the printed form). "
                    "Page 3 (Form 940-V payment voucher) is left blank.")
    return mapping, tuple(warnings)


def fill_940_pdf(store, year, output, *, folder=None, deposits=None, state_inputs=None,
                 signer=None):
    """Write a filled copy of the official 2026 Form 940 to output and return its Path."""
    mapping, _warnings = fields_940(store, year, deposits=deposits, state_inputs=state_inputs,
                                    signer=signer)
    try:
        return irs_forms.fill_form("940", mapping, output, folder=folder)
    except IrsFormError as error:
        raise IrsForm940Error(str(error)) from None
