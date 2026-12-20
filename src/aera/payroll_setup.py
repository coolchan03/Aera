"""Saved employee payroll setup and pay-run creation helpers.

Setup records live in the raw company records group ``payroll_setup`` under ``employees``.
Only inputs are saved: pay rate, filing status, W-4 steps, state certificate allowances,
pretax/posttax deduction labels and amounts, and optional net-pay deposit splits. No tax rate
is stored here; tax arithmetic still comes only from ``aera.payroll_v1`` and its sourced rules.

Deposit splits are a percentage plan with a label (for example the last four digits). The CSV
from :func:`direct_deposit_instruction_csv` is an instruction file for a person or another
system. It is not an ACH file, not a bank submission, and no routing or account number is saved.
"""
import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera.company_records import load_state, update_group
from aera.payroll_v1 import (FILING_STATUSES, EmployeeInput, PayrollV1Error, W4Inputs,
                             run_payroll)
from aera.payroll_run_store import load_all_pay_runs, save_pay_run
from aera.state_payroll_taxes import EMPLOYER_SIZES

GROUP = "payroll_setup"
EMPLOYEES_KEY = "employees"
CENT = Decimal("0.01")
DIRECT_DEPOSIT_NOTICE = ("Instruction file only. This is not an ACH file, not a bank "
                         "submission, and no routing or account number is saved.")


class PayrollSetupError(ValueError):
    """Refused with a reason. Nothing was saved or changed."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise PayrollSetupError(f"{label} must be text")
    clean = value.strip()
    if required and not clean:
        raise PayrollSetupError(f"{label} is required")
    if len(clean) > limit:
        raise PayrollSetupError(f"{label} must be at most {limit} characters")
    return clean


def _decimal(value, label, *, positive=False):
    if isinstance(value, bool) or value is None:
        raise PayrollSetupError(f"{label} must be a number")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise PayrollSetupError(f"{label} must be a number") from None
    if not number.is_finite():
        raise PayrollSetupError(f"{label} must be a finite number")
    if positive and number <= 0:
        raise PayrollSetupError(f"{label} must be greater than zero")
    if number < 0:
        raise PayrollSetupError(f"{label} must be zero or greater")
    return number


def _money_text(value, label, *, positive=False):
    return format(_decimal(value, label, positive=positive).quantize(CENT, rounding=ROUND_HALF_UP), "f")


def _whole(value, label, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        raise PayrollSetupError(f"{label} must be a whole number")
    if not low <= value <= high:
        raise PayrollSetupError(f"{label} must be from {low} to {high}")
    return value


def _flag(value, label):
    if type(value) is not bool:
        raise PayrollSetupError(f"{label} must be true or false")
    return value


def _named_amounts(value, label):
    if value is None:
        return []
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, (list, tuple)):
        items = []
        for entry in value:
            if isinstance(entry, dict) and set(entry) == {"name", "amount"}:
                items.append((entry["name"], entry["amount"]))
            elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                items.append((entry[0], entry[1]))
            else:
                raise PayrollSetupError(f"{label} entries need a name and an amount")
    else:
        raise PayrollSetupError(f"{label} must be a mapping or a list of name and amount pairs")
    seen = set()
    clean = []
    for name, amount in items:
        clean_name = _text(name, f"{label} name", 80, required=True)
        if clean_name in seen:
            raise PayrollSetupError(f"{label} name {clean_name!r} is listed twice")
        seen.add(clean_name)
        clean.append([clean_name, _money_text(amount, f"{label} {clean_name}", positive=True)])
    return clean


def _prior_leave_value(value):
    if value in (None, ""):
        return "0.00"
    if isinstance(value, dict):
        clean = {}
        for name, amount in value.items():
            clean_name = _text(name, "prior_leave_employee program", 120, required=True)
            clean[clean_name] = _money_text(amount, f"prior_leave_employee {clean_name}")
        return clean if clean else "0.00"
    return _money_text(value, "prior_leave_employee")


def _percent_text(value, label, maximum=Decimal("20")):
    number = _decimal(value, label)
    if number > maximum:
        raise PayrollSetupError(f"{label} must be from 0 to {maximum} percent")
    return format(number, "f")


def _deposit_splits(value):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise PayrollSetupError("deposit_splits must be a list")
    clean = []
    total = Decimal("0")
    for index, entry in enumerate(value, start=1):
        if not isinstance(entry, dict) or set(entry) != {"method", "account_ref", "percent"}:
            raise PayrollSetupError("each deposit split needs method, account_ref and percent")
        method = entry["method"]
        if method not in ("check", "direct_deposit"):
            raise PayrollSetupError("deposit split method must be check or direct_deposit")
        ref = _text(entry["account_ref"], f"deposit split {index} account_ref", 40)
        if method == "direct_deposit" and not ref:
            raise PayrollSetupError("a direct deposit split needs an account_ref label (for example last four digits)")
        percent = _decimal(entry["percent"], f"deposit split {index} percent", positive=True)
        if percent > Decimal("100"):
            raise PayrollSetupError("deposit split percent cannot be more than 100")
        total += percent
        clean.append({"method": method, "account_ref": ref, "percent": format(percent, "f")})
    if clean and total != Decimal("100"):
        raise PayrollSetupError("deposit split percentages must add up to exactly 100")
    return clean


def validate_employee_setup(fields):
    """Validate and normalise one employee payroll setup. Returns a JSON-safe record."""
    if not isinstance(fields, dict):
        raise PayrollSetupError("employee payroll setup must be fields")
    allowed = {"employee_id", "name", "employee_status", "state", "filing_status",
               "pay_periods", "pay_type", "salary", "hourly_rate", "regular_hours",
               "overtime_hours", "overtime_threshold", "overtime_multiplier", "w4_step2_box",
               "w4_step3", "w4_step4a", "w4_step4b", "w4_step4c", "pretax", "posttax",
               "state_allowances", "state_line2_allowances", "deposit_splits",
               "include_state_costs", "suta_rate", "suta_construction", "employer_size",
               "prior_state_wages", "prior_leave_employee"}
    unknown = sorted(set(fields) - allowed)
    if unknown:
        raise PayrollSetupError(f"unknown payroll setup field(s): {', '.join(unknown)}")
    required = {"employee_id", "name", "state", "filing_status", "pay_periods", "pay_type"}
    missing = sorted(required - set(fields))
    if missing:
        raise PayrollSetupError(f"missing payroll setup field(s): {', '.join(missing)}")
    employee_id = _text(fields["employee_id"], "employee_id", 64, required=True)
    name = _text(fields["name"], "Employee name", 200, required=True)
    state = _text(fields["state"], "State", 2, required=True).upper()
    if len(state) != 2 or not state.isalpha():
        raise PayrollSetupError("State must be a two-letter code")
    filing_status = fields["filing_status"]
    if filing_status not in FILING_STATUSES:
        raise PayrollSetupError("filing_status must be one of " + ", ".join(FILING_STATUSES))
    pay_periods = _whole(fields["pay_periods"], "pay_periods", 1, 366)
    pay_type = fields["pay_type"]
    if pay_type not in ("salary", "hourly"):
        raise PayrollSetupError("pay_type must be salary or hourly")
    employee_status = fields.get("employee_status", "active")
    if employee_status not in ("active", "inactive"):
        raise PayrollSetupError("employee_status must be active or inactive")
    salary = None
    hourly_rate = None
    regular_hours = None
    overtime_hours = "0.00"
    if pay_type == "salary":
        salary = _money_text(fields.get("salary"), "salary", positive=True)
        if fields.get("hourly_rate") not in (None, ""):
            raise PayrollSetupError("salary employees cannot also have an hourly_rate")
    else:
        hourly_rate = format(_decimal(fields.get("hourly_rate"), "hourly_rate", positive=True), "f")
        regular_hours = format(_decimal(fields.get("regular_hours", "0"), "regular_hours"), "f")
        overtime_hours = format(_decimal(fields.get("overtime_hours", "0"), "overtime_hours"), "f")
        if fields.get("salary") not in (None, ""):
            raise PayrollSetupError("hourly employees cannot also have a salary")
    threshold = format(_decimal(fields.get("overtime_threshold", "40"), "overtime_threshold"), "f")
    multiplier = format(_decimal(fields.get("overtime_multiplier", "1.5"), "overtime_multiplier",
                                positive=True), "f")
    w4 = {
        "step2_box": _flag(fields.get("w4_step2_box", False), "w4_step2_box"),
        "step3": _money_text(fields.get("w4_step3", "0"), "w4_step3"),
        "step4a": _money_text(fields.get("w4_step4a", "0"), "w4_step4a"),
        "step4b": _money_text(fields.get("w4_step4b", "0"), "w4_step4b"),
        "step4c": _money_text(fields.get("w4_step4c", "0"), "w4_step4c"),
    }
    include_state_costs = _flag(fields.get("include_state_costs", False), "include_state_costs")
    raw_suta_rate = fields.get("suta_rate")
    suta_rate = None if raw_suta_rate in (None, "") else _percent_text(raw_suta_rate, "suta_rate")
    suta_construction = _flag(fields.get("suta_construction", False), "suta_construction")
    employer_size = fields.get("employer_size", "standard")
    if employer_size not in EMPLOYER_SIZES:
        raise PayrollSetupError("employer_size must be one of " + ", ".join(EMPLOYER_SIZES))
    prior_state_wages = _money_text(fields.get("prior_state_wages", "0"), "prior_state_wages")
    prior_leave_employee = _prior_leave_value(fields.get("prior_leave_employee"))
    return {
        "employee_id": employee_id,
        "name": name,
        "employee_status": employee_status,
        "state": state,
        "filing_status": filing_status,
        "pay_periods": pay_periods,
        "pay_type": pay_type,
        "salary": salary,
        "hourly_rate": hourly_rate,
        "regular_hours": regular_hours,
        "overtime_hours": overtime_hours,
        "overtime_threshold": threshold,
        "overtime_multiplier": multiplier,
        "w4_step2_box": w4["step2_box"],
        "w4_step3": w4["step3"],
        "w4_step4a": w4["step4a"],
        "w4_step4b": w4["step4b"],
        "w4_step4c": w4["step4c"],
        "pretax": _named_amounts(fields.get("pretax"), "pretax"),
        "posttax": _named_amounts(fields.get("posttax"), "posttax"),
        "state_allowances": _whole(fields.get("state_allowances", 0), "state_allowances", 0, 99),
        "state_line2_allowances": _whole(fields.get("state_line2_allowances", 0),
                                         "state_line2_allowances", 0, 99),
        "deposit_splits": _deposit_splits(fields.get("deposit_splits")),
        "include_state_costs": include_state_costs,
        "suta_rate": suta_rate,
        "suta_construction": suta_construction,
        "employer_size": employer_size,
        "prior_state_wages": prior_state_wages,
        "prior_leave_employee": prior_leave_employee,
    }


def _group(store):
    raw = load_state(store).get(GROUP, {})
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PayrollSetupError("the payroll_setup record group has an unexpected shape")
    return dict(raw)


def _employees(store):
    raw = _group(store).get(EMPLOYEES_KEY, ())
    if not isinstance(raw, (list, tuple)):
        raise PayrollSetupError("saved employee payroll setup has an unexpected shape")
    clean = []
    for item in raw:
        try:
            clean.append(validate_employee_setup(item))
        except PayrollSetupError as error:
            raise PayrollSetupError(f"saved employee payroll setup could not be read: {error}") from None
    return clean


def list_employee_setups(store):
    return _employees(store)


def get_employee_setup(store, employee_id):
    wanted = _text(employee_id, "employee_id", 64, required=True)
    for item in _employees(store):
        if item["employee_id"] == wanted:
            return item
    raise PayrollSetupError(f"no saved payroll setup for employee {wanted!r}")


def save_employee_setup(store, fields, employee_id=None):
    """Save (add or replace) one employee payroll setup. Returns the saved record."""
    data = dict(fields) if isinstance(fields, dict) else fields
    if employee_id is not None and isinstance(data, dict):
        if data.get("employee_id") not in (None, "", employee_id):
            raise PayrollSetupError("employee_id in fields does not match the requested employee")
        data["employee_id"] = employee_id
    clean = validate_employee_setup(data)

    def mutate(current):
        group = _group_from(current)
        employees = list(group.get(EMPLOYEES_KEY, ()))
        replaced = False
        for index, item in enumerate(employees):
            if isinstance(item, dict) and item.get("employee_id") == clean["employee_id"]:
                employees[index] = clean
                replaced = True
                break
        if not replaced:
            employees.append(clean)
        group[EMPLOYEES_KEY] = employees
        return group, clean

    return update_group(store, GROUP, dict, mutate)


def _group_from(current):
    if current is None:
        return {}
    if not isinstance(current, dict):
        raise PayrollSetupError("the payroll_setup record group has an unexpected shape")
    return dict(current)


def remove_employee_setup(store, employee_id):
    wanted = _text(employee_id, "employee_id", 64, required=True)
    before = [item["employee_id"] for item in _employees(store)]
    if wanted not in before:
        raise PayrollSetupError(f"no saved payroll setup for employee {wanted!r}")

    def mutate(current):
        group = _group_from(current)
        group[EMPLOYEES_KEY] = [item for item in group.get(EMPLOYEES_KEY, ())
                                if not (isinstance(item, dict) and item.get("employee_id") == wanted)]
        return group, wanted

    return update_group(store, GROUP, dict, mutate)


def employee_input_from_setup(record, *, prior_ss="0", prior_medicare="0", prior_futa="0",
                              employee_id=None, prior_state_wages=None, prior_leave_employee=None):
    """Build the payroll_v1 EmployeeInput from a saved setup record.

    Refuses an inactive employee. Prior wage amounts are caller-supplied (for example from saved
    year-to-date results); nothing is guessed.
    """
    clean = validate_employee_setup(record)
    if employee_id is not None and employee_id != clean["employee_id"]:
        raise PayrollSetupError("the setup record belongs to a different employee")
    if clean["employee_status"] != "active":
        raise PayrollSetupError(f"employee {clean['employee_id']} is not active")
    w4 = W4Inputs(clean["w4_step2_box"], Decimal(clean["w4_step3"]), Decimal(clean["w4_step4a"]),
                  Decimal(clean["w4_step4b"]), Decimal(clean["w4_step4c"]))
    state_wages_text = (clean["prior_state_wages"] if prior_state_wages is None
                        else _money_text(prior_state_wages, "prior_state_wages"))
    leave_prior = (clean["prior_leave_employee"] if prior_leave_employee is None
                   else _prior_leave_value(prior_leave_employee))
    if isinstance(leave_prior, dict):
        leave_prior_value = {name: Decimal(amount) for name, amount in leave_prior.items()}
    else:
        leave_prior_value = Decimal(leave_prior)
    return EmployeeInput(
        employee_id=clean["employee_id"], name=clean["name"], state=clean["state"],
        filing_status=clean["filing_status"], pay_periods=clean["pay_periods"],
        regular_hours=clean["regular_hours"], overtime_hours=Decimal(clean["overtime_hours"]),
        hourly_rate=clean["hourly_rate"], salary=clean["salary"],
        overtime_threshold=Decimal(clean["overtime_threshold"]),
        overtime_multiplier=Decimal(clean["overtime_multiplier"]), w4=w4,
        pretax=tuple((name, Decimal(amount)) for name, amount in clean["pretax"]),
        posttax=tuple((name, Decimal(amount)) for name, amount in clean["posttax"]),
        prior_ss=Decimal(str(prior_ss)), prior_medicare=Decimal(str(prior_medicare)),
        prior_futa=Decimal(str(prior_futa)), state_allowances=clean["state_allowances"],
        state_line2_allowances=clean["state_line2_allowances"],
        include_state_costs=clean["include_state_costs"],
        suta_rate=(None if clean["suta_rate"] is None else Decimal(clean["suta_rate"])),
        suta_construction=clean["suta_construction"], employer_size=clean["employer_size"],
        prior_state_wages=Decimal(state_wages_text), prior_leave_employee=leave_prior_value)


def effective_rule_for(records, on_date, *, label="rule"):
    """Pick the one effective-dated rule covering on_date.

    Each record needs effective_from (YYYY-MM-DD) and may have effective_to (inclusive). Missing,
    invalid, or overlapping records refuse. This is a lookup helper only; it does not invent
    any rate or rule value.
    """
    try:
        day = on_date if isinstance(on_date, date) else date.fromisoformat(str(on_date))
    except ValueError:
        raise PayrollSetupError("effective date must be YYYY-MM-DD") from None
    if not isinstance(records, (list, tuple)) or not records:
        raise PayrollSetupError(f"no effective-dated records for {label}")
    matches = []
    for item in records:
        if not isinstance(item, dict) or "effective_from" not in item:
            raise PayrollSetupError(f"{label} records need effective_from")
        try:
            start = date.fromisoformat(str(item["effective_from"]))
            end = date.fromisoformat(str(item["effective_to"])) if item.get("effective_to") else None
        except ValueError:
            raise PayrollSetupError(f"{label} effective dates must be YYYY-MM-DD") from None
        if end is not None and end < start:
            raise PayrollSetupError(f"{label} effective_to is before effective_from")
        if start <= day and (end is None or day <= end):
            matches.append(item)
    if not matches:
        raise PayrollSetupError(f"no {label} effective on {day.isoformat()}")
    if len(matches) > 1:
        raise PayrollSetupError(f"more than one {label} is effective on {day.isoformat()}")
    return matches[0]


def create_saved_pay_run(store, *, run_id, pay_date, employee_ids, preparer, year, rules,
                         prior=None):
    """Create and save a draft pay run from saved employee setups.

    Refuses a duplicate run_id (including archived history), a missing setup, an inactive
    employee, or any payroll_v1 refusal. Nothing is saved on refusal.
    """
    run_id = _text(run_id, "run_id", 80, required=True)
    if any(run.run_id == run_id for run in load_all_pay_runs(store)):
        raise PayrollSetupError(f"a pay run with id {run_id!r} already exists")
    if not isinstance(pay_date, date):
        raise PayrollSetupError("pay_date must be a date")
    if not isinstance(employee_ids, (list, tuple)) or not employee_ids:
        raise PayrollSetupError("choose at least one employee")
    if len(set(employee_ids)) != len(employee_ids):
        raise PayrollSetupError("an employee is listed twice")
    prior = prior or {}
    employees = []
    for employee_id in employee_ids:
        record = get_employee_setup(store, employee_id)
        values = prior.get(employee_id, {}) if isinstance(prior, dict) else {}
        if not isinstance(values, dict):
            raise PayrollSetupError("prior wage inputs must be a mapping per employee")
        employees.append(employee_input_from_setup(
            record, prior_ss=values.get("prior_ss", "0"),
            prior_medicare=values.get("prior_medicare", "0"),
            prior_futa=values.get("prior_futa", "0"),
            prior_state_wages=values.get("prior_state_wages"),
            prior_leave_employee=values.get("prior_leave_employee")))
    try:
        run = run_payroll(run_id, pay_date, employees, preparer, year, rules)
    except PayrollV1Error:
        raise
    save_pay_run(store, run)
    return run


def _split_amounts(net, splits):
    """Exact cent split of net pay across percentages; the last row takes the remainder."""
    amounts = []
    allocated = Decimal("0.00")
    for index, split in enumerate(splits):
        if index == len(splits) - 1:
            amount = net - allocated
            if amount < 0:
                raise PayrollSetupError("net pay is too small to split with these percentages")
        else:
            amount = (net * Decimal(split["percent"]) / Decimal("100")).quantize(
                CENT, rounding=ROUND_HALF_UP)
            allocated += amount
        amounts.append(amount)
    return amounts


def direct_deposit_instruction_csv(store, run):
    """CSV rows for the net pay of one saved run, split by each employee's saved plan.

    No routing or account number is read or written. The file says it is only an instruction
    file, not ACH and not a bank submission.
    """
    if not getattr(run, "results", None):
        raise PayrollSetupError("the run has no employee results")
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["employee_id", "employee_name", "method", "account_ref", "amount", "note"])
    for result in run.results:
        try:
            setup = get_employee_setup(store, result.employee_id)
            splits = setup["deposit_splits"]
        except PayrollSetupError:
            splits = []
        net = Decimal(result.net_pay).quantize(CENT, rounding=ROUND_HALF_UP)
        if net < 0:
            raise PayrollSetupError(f"{result.employee_id}: net pay is negative")
        if not splits:
            splits = [{"method": "check", "account_ref": "", "percent": "100"}]
        for split, amount in zip(splits, _split_amounts(net, splits)):
            writer.writerow([result.employee_id, result.name, split["method"],
                             split["account_ref"], format(amount, "f"), DIRECT_DEPOSIT_NOTICE])
    return output.getvalue()
