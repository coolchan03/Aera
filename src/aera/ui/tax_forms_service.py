"""Tax form inputs and results for the Tax forms screen. No Qt here.

Employer, employee and vendor tax details are saved in the company file (records group
"tax_profile"). They include taxpayer numbers: only roles allowed to run payroll may read them."""
from decimal import Decimal, InvalidOperation

from aera import security, tax_forms
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore

FORMS = {"941": "Form 941 (quarterly)", "940": "Form 940 (annual FUTA)", "944": "Form 944 (annual)",
         "w2": "Form W-2 (one employee)", "w3": "Form W-3 (worksheet)",
         "945": "Form 945 (backup withholding)", "nec": "Form 1099-NEC (one vendor)", "1096": "Form 1096 (worksheet)",
         "w2c": "Form W-2c (correct one employee)", "w3c": "Form W-3c (worksheet for the W-2c forms)",
         "941x": "Form 941-X (correct a filed quarter)",
         "txwages": "Texas wage report upload file (TxUS CSV)",
         "dewages": "Delaware paid leave wage upload file (CSV)",
         "mswages": "Mississippi wage report upload file (MDES ICESA UIWAGE.TXT)",
         "deuiwages": "Delaware unemployment wage upload file (UC-8A, .txt)",
         "w4": "Form W-4 (blank, for an employee)",
         "w9": "Form W-9 (blank, for a vendor)"}
YEARS_BY_FORM = {"txwages": (2026, 2027), "mswages": (2026, 2027), "deuiwages": (2026, 2027)}  # every other form is the 2026 revision only
YEARS = ("2026", "2027")
FIELDS = {
    "employer": ("name", "ein", "trade_name", "address", "city", "state", "zip", "state_id", "contact",
                 "phone", "email", "de_ui_account"),
    "employees": ("ssn", "first", "last", "address", "city", "state", "zip", "middle", "de_hours", "de_weeks", "reported_wages",
                  "reported_federal_tax", "reported_ss_wages", "reported_ss_tax", "reported_medicare_wages",
                  "reported_medicare_tax", "reported_ss_tips"),
    "filed_941": ("line_2", "line_3", "line_5a", "line_5c", "line_5d", "line_7", "date_errors_found",
                  "explanation", "employees_on_12th"),
    "payees": ("reports_1099", "tin", "name", "address", "city", "state", "zip", "corrected", "cash_tips", "ttoc",
               "overtime", "golden_parachute", "federal_withheld", "state_withheld", "state_number", "state_income",
               "direct_sales"),
}
_REPORTED = dict(zip("1234567", FIELDS["employees"][-7:]))


def _store(workspace):
    if workspace is None:
        raise tax_forms.TaxFormError("No company is open.")
    security.permit(workspace.path, "payroll")
    return CompanyStore(workspace.path)


def profile(workspace):
    saved = load_state(_store(workspace)).get("tax_profile") or {}
    return {"employer": dict(saved.get("employer") or {}), "employees": dict(saved.get("employees") or {}),
            "payees": dict(saved.get("payees") or {}), "filed_941": dict(saved.get("filed_941") or {})}


def save_details(workspace, group, key, values):
    if group not in FIELDS:
        raise tax_forms.TaxFormError(f"Unknown details group {group!r}.")
    clean = {f: str(values.get(f, "")).strip() for f in FIELDS[group]}

    def mutate(current):
        data = dict(current or {})
        if group == "employer":
            data["employer"] = clean
        else:
            data[group] = dict(data.get(group) or {}, **{key: clean})
        return data, clean

    return update_group(_store(workspace), "tax_profile", dict, mutate)


def _runs(workspace):
    _store(workspace)
    from aera.ui.worksheet_logic import runs_with_openings
    return runs_with_openings(workspace)


def vendor_payments(workspace, *, by_card=False):
    """(vendor id, date, amount) for money paid on bills, less refunds of it. by_card gives the payments made
    from a credit card account instead: the card company reports those on Form 1099-K, so they stay off 1099-NEC."""
    from aera import arap_posting
    from aera.ui import services
    state = load_state(_store(workspace))
    book = state.get("receivables")
    if book is None:
        return []
    paid_from = state.get(arap_posting.DEPOSIT_TO_GROUP) or {}
    types = services.company_types(workspace)[0]
    links = arap_posting.read_links(CompanyStore(workspace.path))
    out = []
    for doc in book.to_dict()["documents"]:
        if doc["kind"] != "AP":
            continue
        wanted = {payment_id for payment_id, _amount, _on in doc["payments"]
                  if (str(types.get(paid_from.get(payment_id), "")).upper() == "CREDIT") == by_card}
        out += [(doc["party"], on, amount) for payment_id, amount, on in doc["payments"]
                if on and payment_id in wanted]
        for refund_id, payment_id, amount in doc["refunds"]:
            link = links.get(f"{doc['id']}/{refund_id}")
            if payment_id in wanted:
                out.append((doc["party"], link.posted_on if link else doc["posted_on"], str(-Decimal(amount))))
    for credit in book.credit_sources("AP"):  # a vendor credit paid to us in cash
        for use in book.credit_uses(credit["id"]):
            into = (state.get(arap_posting.DEPOSIT_TO_GROUP) or {}).get(use["id"])
            if not use["doc_id"] and (str(types.get(into, "")).upper() == "CREDIT") == by_card:
                out.append((credit["party"], use["on"], str(-use["amount"])))
    return out


def subjects(workspace):
    """(label, (group, key)) for the details editor: the employer, paid employees, then vendors."""
    from aera import party_book
    store = _store(workspace)
    out = [("Employer", ("employer", ""))]
    try:
        paid = tax_forms.employees_paid(_runs(workspace))
    except tax_forms.TaxFormError:
        paid = []
    out += [(f"Employee: {name}", ("employees", identity)) for identity, name in paid]
    out += [(f"Form 941 as filed: quarter {n}", ("filed_941", str(n))) for n in range(1, 5)]
    out += [(f"Vendor: {p['name']}", ("payees", p["id"]))
            for p in party_book.list_parties(store) if p["kind"] == "vendor"]
    return out


def _payees(workspace):
    saved = profile(workspace)["payees"]
    flagged = {k for k, v in saved.items() if v.get("reports_1099", "").lower() in ("yes", "y", "true")}
    from aera import backup_withholding
    recorded = backup_withholding.totals(CompanyStore(workspace.path), tax_forms.YEAR)
    for vendor, total in recorded.items():
        if vendor in saved and not saved[vendor].get("federal_withheld", "").strip():
            saved[vendor] = dict(saved[vendor], federal_withheld=f"{total:.2f}")
    withheld = {k for k in flagged if saved[k].get("federal_withheld", "").strip() not in ("", "0", "0.00")}
    return saved, tax_forms.nec_totals(vendor_payments(workspace), flagged, withheld=withheld)


def default_subject(workspace, form, current):
    """The details entry a one-person form should use: the current one when it fits, else the first."""
    group = {"w2": "employees", "w2c": "employees", "w4": "employees", "nec": "payees", "w9": "payees"}.get(form)
    if group is None:
        return current
    keys = [value[1] for _label, value in subjects(workspace) if value[0] == group]
    if group == "payees" and form == "nec":
        _saved, totals = _payees(workspace)
        keys = [k for k in keys if k in totals]
    if current and current[0] == group and current[1] in keys:
        return current
    return (group, keys[0]) if keys else current


def build(workspace, form, *, quarter=1, subject=("employer", ""), deposits="0", year=None):
    """(lines to show, function returning the PDF bytes). Raises TaxFormError with what is missing."""
    info = profile(workspace)
    employer = info["employer"]
    try:
        paid_in = Decimal(str(deposits).strip() or "0")
    except InvalidOperation:
        raise tax_forms.TaxFormError(f"Deposits {deposits!r} is not an amount.") from None
    year = year or tax_forms.YEAR
    if year != tax_forms.YEAR and form not in YEARS_BY_FORM:
        raise tax_forms.TaxFormError(f"Only the {tax_forms.YEAR} version of this form is available. Nothing was "
                                     f"filled in for {year}.")
    if year not in YEARS_BY_FORM.get(form, (tax_forms.YEAR,)):
        raise tax_forms.TaxFormError(f"This file cannot be made for {year}.")
    group, key = subject
    if form in ("941", "944", "940", "w2", "w3"):
        runs = _runs(workspace)
        if form == "941":
            typed = info["filed_941"].get(str(quarter), {}).get("employees_on_12th", "")
            if typed and not typed.isdigit():
                raise tax_forms.TaxFormError("Employees on the 12th must be a whole number.")
            values = tax_forms.form_941(runs, quarter, deposits=paid_in,
                                        employees_on_12th=int(typed) if typed else None)
            make = lambda: tax_forms.pdf_941(values, employer, quarter)
        elif form == "944":
            values = tax_forms.form_944(runs, deposits=paid_in)
            make = lambda: tax_forms.pdf_944(values, employer)
        elif form == "940":
            values = tax_forms.form_940(runs, deposits=paid_in)
            make = lambda: tax_forms.pdf_940(values, employer)
        elif form == "w3":
            values = tax_forms.form_w3(runs)
            make = lambda: tax_forms.pdf_w3(values, employer)
        else:
            if group != "employees":
                raise tax_forms.TaxFormError("Choose an employee under Details first.")
            values = tax_forms.form_w2(runs, key)
            make = lambda: tax_forms.pdf_w2(values, employer, info["employees"].get(key, {}))
    elif form == "txwages":
        from aera import state_returns, txus
        try:
            content = txus.wage_file(_runs(workspace), quarter, employer, info["employees"], year)
        except (txus.TxusError, state_returns.StateReturnError) as error:
            raise tax_forms.TaxFormError(str(error)) from None
        rows = content.decode().splitlines()
        values = {"employees": len(rows) - 3, "file": "Upload this CSV in the Texas Unemployment System (TxUS)."}
        make = lambda: content
    elif form == "mswages":
        from aera import mswages, state_returns
        try:
            content = mswages.wage_file(_runs(workspace), quarter, employer, info["employees"], year)
        except (mswages.MsWagesError, state_returns.StateReturnError) as error:
            raise tax_forms.TaxFormError(str(error)) from None
        values = {"employees": len(content.decode().splitlines()),
                  "file": "Upload this file, named UIWAGE.TXT, with the UI-2 in the MDES employer portal."}
        make = lambda: content
    elif form == "deuiwages":
        from aera import deuiwages, state_returns
        try:
            content = deuiwages.wage_file(_runs(workspace), quarter, employer, info["employees"], year)
        except (deuiwages.DeUiWagesError, state_returns.StateReturnError) as error:
            raise tax_forms.TaxFormError(str(error)) from None
        values = {"employees": len(content.decode().splitlines()) - 1,
                  "file": "Upload this .txt file with the UC-8 to the Delaware Division of Unemployment Insurance."}
        make = lambda: content
    elif form == "dewages":
        from aera import dewages
        try:
            content = dewages.wage_file(_runs(workspace), quarter, employer, info["employees"])
        except dewages.DeWagesError as error:
            raise tax_forms.TaxFormError(str(error)) from None
        values = {"employees": len(content.decode().splitlines()) - 1,
                  "file": "Upload this CSV in Delaware LaborFirst. It is the paid leave report, not the UC-8."}
        make = lambda: content
    elif form == "945":
        from aera import backup_withholding
        withheld = backup_withholding.totals(CompanyStore(workspace.path), tax_forms.YEAR)
        values = tax_forms.form_945(withheld, paid_in)
        make = lambda: tax_forms.pdf_945(values, employer)
    elif form == "w2c":
        if group != "employees":
            raise tax_forms.TaxFormError("Choose an employee under Details first.")
        values = tax_forms.form_w2(_runs(workspace), key)
        person = info["employees"].get(key, {})
        previous = {box: person.get(field, "") for box, field in _REPORTED.items()}
        make = lambda: tax_forms.pdf_w2c(values, employer, person, previous)
    elif form == "w3c":
        previous = {identity: {box: person.get(field, "") for box, field in _REPORTED.items()}
                    for identity, person in info["employees"].items()}
        values = tax_forms.form_w3c(_runs(workspace), previous)
        make = lambda: tax_forms.pdf_w3c(values, employer)
    elif form == "941x":
        filed = info["filed_941"].get(str(quarter), {})
        values = tax_forms.form_941x(_runs(workspace), quarter,
                                     {k.split("_", 1)[1]: v for k, v in filed.items() if k.startswith("line_")})
        make = lambda: tax_forms.pdf_941x(values, employer, quarter, discovered=filed.get("date_errors_found", ""),
                                          explanation=filed.get("explanation", ""))
    elif form in ("w4", "w9"):
        wanted = "employees" if form == "w4" else "payees"
        if group != wanted:
            raise tax_forms.TaxFormError("Choose " + ("an employee" if form == "w4" else "a vendor")
                                         + " under Details first.")
        if form == "w4":
            person = info["employees"].get(key, {})
            make = lambda: tax_forms.pdf_w4(employer, person)
        else:
            names = {value: label.split(": ", 1)[-1] for label, value in subjects(workspace)}
            vendor = dict(info["payees"].get(key, {}))
            vendor["name"] = vendor.get("name") or names.get(("payees", key), "")
            person = vendor
            make = lambda: tax_forms.pdf_w9(vendor, employer)
        values = {"filled in": person.get("name") or f"{person.get('first', '')} {person.get('last', '')}".strip()}
    elif form in ("nec", "1096"):
        payees, totals = _payees(workspace)
        if not totals:
            raise tax_forms.TaxFormError("No vendor marked for 1099 was paid $2,000 or more in 2026.")
        if form == "1096":
            values = {"count": len(totals), "total": sum(totals.values())}
            make = lambda: tax_forms.pdf_1096(values, employer)
        else:
            if group != "payees" or key not in totals:
                raise tax_forms.TaxFormError(
                    "Under Details choose a vendor marked for 1099 and paid $2,000 or more in 2026.")
            values = {"1a": totals[key]}
            values.update({k.replace("_", " "): payees[key][k]
                           for k in (*tax_forms.NEC_MONEY_BOXES, "ttoc", "state_number") if payees[key].get(k)})
            corrected = payees[key].get("corrected", "").lower() in ("yes", "y", "true")
            make = lambda: tax_forms.pdf_1099nec(totals[key], employer, payees[key], corrected=corrected)
    else:
        raise tax_forms.TaxFormError(f"Unknown form {form!r}.")
    lines = [(name, ", ".join(value) if isinstance(value, tuple) else str(value))
             for name, value in values.items()]
    if form == "w3":
        lines += [(f"difference from the 941s: {name}", str(amount))
                  for name, amount in tax_forms.w3_941_differences(runs).items()]
    if form == "941":
        lines += [(f"Schedule B {day.isoformat()}", str(amount))
                  for day, amount in tax_forms.schedule_b(runs, quarter).items()]
    return lines, make
