"""State tax payment worksheet: payroll totals from saved pay runs, payment details and sales tax lines.

The payroll worksheet only adds the amounts saved in pay-run results, grouped by employee state
and calendar quarter. It applies no tax rules. This version runs payroll only for states with no
wage income tax, so the state income tax withheld column is zero for every supported state. State
unemployment tax and every other state tax are not calculated in this version.

Payment details (agency name, payment website, phone, account reference, notes and the source of
the details) are typed by the user and saved in the company file's state_tax_pay record group.

Sales tax: the state-level reference rates come from official state tax agency pages read on
2026-12-19 (see aera.state_sales_tax_rates). They are a researched reference only and are NOT
applied to invoices. Local sales tax lines (city, county or other locality) are typed by the user
with a rate and a source, and are saved in the company file's state_sales_tax record group. They
are not applied to invoices either.

This is a worksheet, not a tax form and not a filing.
"""
import csv
import io
import re
from decimal import Decimal, InvalidOperation

from aera import state_sales_tax_rates
from aera.company_records import load_state, update_group
from aera.payroll_summary import PayrollSummaryError, quarter_of, saved_runs

GROUP = "state_tax_pay"
LOCAL_GROUP = "state_sales_tax"
CENT = Decimal("0.01")
QUARTER_ORDER = {"Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4}
_STATE = re.compile(r"^[A-Z]{2}$")
LIMITS = ("This report only adds the amounts saved in pay-run results; it applies no tax rules.",
          "This version runs payroll only for states with no wage income tax, so state income tax "
          "withheld is zero.",
          "State unemployment tax and other state taxes are not calculated in this version.",
          "Payment details are typed by you. Aera supplies no rate, due date, address or website.",
          "State sales tax rates are a researched reference from official state agency pages checked "
          f"{state_sales_tax_rates.CHECKED}; they are not applied to invoices and may change.",
          "Local sales tax lines are typed by you and need a source; they are not applied to invoices.",
          "This is a worksheet, not a tax form and not a filing.")
_FIELDS = (("agency", "Agency name", 120, True), ("pay_url", "Payment website", 300, False),
           ("phone", "Phone", 60, False), ("account_ref", "Account reference", 120, False),
           ("notes", "Notes", 500, False), ("source", "Source of the details", 300, True))


class StateTaxReportError(ValueError):
    """Refused with a reason."""


def _q(value):
    return Decimal(value).quantize(CENT)


def _year(value):
    if isinstance(value, bool):
        raise StateTaxReportError("Year must be a whole number from 1900 to 2200.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise StateTaxReportError("Year must be a whole number from 1900 to 2200.") from None
    if str(value).strip() != str(number) or not 1900 <= number <= 2200:
        raise StateTaxReportError("Year must be a whole number from 1900 to 2200.")
    return number


def _state(value):
    if not isinstance(value, str) or not _STATE.match(value.strip()):
        raise StateTaxReportError("State must be a two-letter code, for example TX.")
    return value.strip()


def _clean(value, label, limit, required):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise StateTaxReportError(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise StateTaxReportError(f"{label} is required.")
    if len(clean) > limit:
        raise StateTaxReportError(f"{label} must be at most {limit} characters.")
    return clean


def _clean_record(record):
    if not isinstance(record, dict):
        raise StateTaxReportError("Saved state payment details have an unexpected shape.")
    state = _state(record.get("state", ""))
    out = {"state": state}
    for key, label, limit, required in _FIELDS:
        out[key] = _clean(record.get(key, ""), label, limit, required)
    url = out["pay_url"]
    if url and (not (url.startswith("https://") or url.startswith("http://")) or " " in url):
        raise StateTaxReportError("Payment website must start with https:// or http:// and have no spaces.")
    return out


def _empty_group():
    return {"states": {}}


def _validated(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("states", {}), dict):
        raise StateTaxReportError("Saved state payment details have an unexpected shape.")
    states = {}
    for key, record in raw.get("states", {}).items():
        try:
            clean = _clean_record(record)
        except StateTaxReportError as error:
            raise StateTaxReportError(f"Saved state payment details could not be read: {error}") from None
        if clean["state"] != key:
            raise StateTaxReportError("Saved state payment details could not be read: the state key does not match.")
        states[key] = clean
    return {"states": states}


def payment_info(store):
    """Saved payment details by state code. Raises StateTaxReportError on damaged data."""
    try:
        raw = load_state(store).get(GROUP, _empty_group())
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise StateTaxReportError(f"Saved state payment details could not be read: {error}") from None
    return _validated(raw)["states"]


def save_state_info(store, fields):
    """Save or replace the typed payment details for one state. Returns the saved record."""
    if not isinstance(fields, dict):
        raise StateTaxReportError("Payment details must be fields.")
    clean = _clean_record(fields)

    def mutate(group):
        current = _validated(group)
        states = dict(current["states"])
        states[clean["state"]] = clean
        return {"states": states}, clean

    return update_group(store, GROUP, _empty_group, mutate)


def remove_state_info(store, state):
    """Remove saved payment details for one state. Returns the removed record."""
    code = _state(state)

    def mutate(group):
        current = _validated(group)
        states = dict(current["states"])
        if code not in states:
            raise StateTaxReportError(f"No payment details are saved for {code}.")
        removed = states.pop(code)
        return {"states": states}, removed

    return update_group(store, GROUP, _empty_group, mutate)


def _rate_percent(value):
    """Exact percent from 0 to 20, stored as a normalised decimal string."""
    if isinstance(value, bool) or isinstance(value, float):
        raise StateTaxReportError("Rate percent must be a number, for example 8.25.")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, str)):
        text = str(value).strip()
        if not text:
            raise StateTaxReportError("Rate percent is required.")
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise StateTaxReportError("Rate percent must be a number, for example 8.25.") from None
    else:
        raise StateTaxReportError("Rate percent must be a number, for example 8.25.")
    if not number.is_finite():
        raise StateTaxReportError("Rate percent must be a number, for example 8.25.")
    if number < 0 or number > 20:
        raise StateTaxReportError("Rate percent must be from 0 to 20.")
    text = format(number.normalize(), "f")
    return "0" if text in ("-0", "") else text


def _local_key(state, locality):
    return f"{state}|{locality.casefold()}"


def _clean_local(record):
    if not isinstance(record, dict):
        raise StateTaxReportError("Saved local sales tax lines have an unexpected shape.")
    state = _state(record.get("state", ""))
    locality = _clean(record.get("locality", ""), "Locality", 120, True)
    rate = _rate_percent(record.get("rate_percent", ""))
    source = _clean(record.get("source", ""), "Source", 300, True)
    notes = _clean(record.get("notes", ""), "Notes", 300, False)
    return {"state": state, "locality": locality, "rate_percent": rate, "source": source, "notes": notes}


def _empty_local_group():
    return {"entries": {}}


def _validated_local(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("entries", {}), dict):
        raise StateTaxReportError("Saved local sales tax lines have an unexpected shape.")
    entries = {}
    for key, record in raw.get("entries", {}).items():
        try:
            clean = _clean_local(record)
        except StateTaxReportError as error:
            raise StateTaxReportError(f"Saved local sales tax lines could not be read: {error}") from None
        if _local_key(clean["state"], clean["locality"]) != key:
            raise StateTaxReportError("Saved local sales tax lines could not be read: the entry key does not match.")
        entries[key] = clean
    return {"entries": entries}


def local_sales_taxes(store):
    """Local sales tax lines typed by the user, sorted by state then locality. Refuses damaged data."""
    try:
        raw = load_state(store).get(LOCAL_GROUP, _empty_local_group())
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise StateTaxReportError(f"Saved local sales tax lines could not be read: {error}") from None
    entries = _validated_local(raw)["entries"]
    return sorted(entries.values(), key=lambda record: (record["state"], record["locality"].casefold()))


def save_local_sales_tax(store, fields):
    """Save or replace one typed local sales tax line (same state and locality). Returns the record."""
    if not isinstance(fields, dict):
        raise StateTaxReportError("Local sales tax fields must be fields.")
    clean = _clean_local(fields)

    def mutate(group):
        current = _validated_local(group)
        entries = dict(current["entries"])
        key = _local_key(clean["state"], clean["locality"])
        for existing in list(entries):
            if entries[existing]["state"] == clean["state"] and entries[existing]["locality"].casefold() == clean["locality"].casefold():
                del entries[existing]
        entries[key] = clean
        return {"entries": entries}, clean

    return update_group(store, LOCAL_GROUP, _empty_local_group, mutate)


def remove_local_sales_tax(store, state, locality):
    """Remove the typed local sales tax line for one state and locality. Returns the removed record."""
    code = _state(state)
    name = _clean(locality, "Locality", 120, True)

    def mutate(group):
        current = _validated_local(group)
        entries = dict(current["entries"])
        wanted = _local_key(code, name)
        match = wanted if wanted in entries else next(
            (key for key, record in entries.items()
             if record["state"] == code and record["locality"].casefold() == name.casefold()), None)
        if match is None:
            raise StateTaxReportError(f"No local sales tax line is saved for {name}, {code}.")
        removed = entries.pop(match)
        return {"entries": entries}, removed

    return update_group(store, LOCAL_GROUP, _empty_local_group, mutate)


def sales_tax_reference(code):
    """Researched state sales tax reference row for a state code, or None for an unknown code."""
    return state_sales_tax_rates.reference(code)


def all_sales_tax_references():
    """All 51 researched state sales tax reference rows."""
    return state_sales_tax_rates.references()


def _runs(store):
    try:
        return saved_runs(store)
    except PayrollSummaryError as error:
        raise StateTaxReportError(str(error)) from None


def payment_report(store, year):
    """State and quarter rows for saved pay runs in a year, with payment details, sales tax reference and limits."""
    wanted = _year(year)
    buckets = {}
    for run in _runs(store):
        if run.pay_date.year != wanted:
            continue
        quarter = quarter_of(run.pay_date)
        for result in run.results:
            key = (result.state, quarter)
            bucket = buckets.setdefault(key, {"employees": set(), "gross": Decimal("0.00"),
                                              "state_income_tax": Decimal("0.00")})
            bucket["employees"].add(result.employee_id)
            bucket["gross"] += result.gross
            bucket["state_income_tax"] += result.state_income_tax
    rows = []
    for (state, quarter) in sorted(buckets, key=lambda k: (k[0], QUARTER_ORDER[k[1]])):
        bucket = buckets[(state, quarter)]
        rows.append({"state": state, "quarter": quarter, "employee_count": len(bucket["employees"]),
                     "gross": _q(bucket["gross"]), "state_income_tax": _q(bucket["state_income_tax"])})
    infos = payment_info(store)
    locals_ = local_sales_taxes(store)
    states = []
    for code in sorted({row["state"] for row in rows}):
        own = [row for row in rows if row["state"] == code]
        employees = set()
        for run in _runs(store):
            if run.pay_date.year != wanted:
                continue
            employees.update(result.employee_id for result in run.results if result.state == code)
        info = infos.get(code)
        states.append({"state": code, "quarters": [row["quarter"] for row in own],
                       "employee_count": len(employees),
                       "gross": _q(sum((row["gross"] for row in own), Decimal("0.00"))),
                       "state_income_tax": _q(sum((row["state_income_tax"] for row in own), Decimal("0.00"))),
                       "info": info, "sales_tax_reference": sales_tax_reference(code),
                       "local_sales_taxes": [entry for entry in locals_ if entry["state"] == code]})
    totals = {"employee_count": sum(state["employee_count"] for state in states),
              "gross": _q(sum((row["gross"] for row in rows), Decimal("0.00"))),
              "state_income_tax": _q(sum((row["state_income_tax"] for row in rows), Decimal("0.00")))}
    missing = [state["state"] for state in states if state["info"] is None]
    return {"year": wanted, "rows": rows, "states": states, "totals": totals,
            "missing_info": missing, "limits": LIMITS,
            "sales_tax_reference": all_sales_tax_references(), "local_sales_taxes": locals_}


_CSV_COLUMNS = (("State", "state"), ("Quarter", "quarter"), ("Employees", "employee_count"),
                ("Gross wages", "gross"), ("State income tax withheld", "state_income_tax"))
_REFERENCE_COLUMNS = ("State", "Name", "State rate percent", "Rate kind", "Local sales tax",
                      "Agency", "Source URL", "Checked", "Note")
_LOCAL_COLUMNS = ("State", "Locality", "Rate percent", "Source", "Notes")


def report_csv(report):
    """CSV text of the worksheet rows, a TOTAL row, the researched reference table and typed local lines."""
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([label for label, _ in _CSV_COLUMNS])
    for row in report["rows"]:
        writer.writerow([str(row["state"]), row["quarter"], str(row["employee_count"]),
                         format(_q(row["gross"]), "f"), format(_q(row["state_income_tax"]), "f")])
    totals = report["totals"]
    writer.writerow(["TOTAL", "", str(totals["employee_count"]), format(_q(totals["gross"]), "f"),
                     format(_q(totals["state_income_tax"]), "f")])
    writer.writerow([])
    writer.writerow(["State sales tax reference (researched reference; not applied to invoices)"])
    writer.writerow(_REFERENCE_COLUMNS)
    for ref in report.get("sales_tax_reference") or all_sales_tax_references():
        writer.writerow([ref["code"], ref["name"],
                         "none" if ref["rate_percent"] is None else format(ref["rate_percent"], "f"),
                         ref["rate_kind"], ref["local_tax"], ref["agency"], ref["url"], ref["checked"],
                         ref["note"]])
    writer.writerow([])
    writer.writerow(["Local sales tax rates (typed by you)"])
    writer.writerow(_LOCAL_COLUMNS)
    for entry in report.get("local_sales_taxes") or []:
        writer.writerow([entry["state"], entry["locality"], entry["rate_percent"], entry["source"],
                         entry["notes"]])
    return output.getvalue()
