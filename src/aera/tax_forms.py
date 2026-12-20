"""Draft tax form worksheets from saved Aera records: W-2, W-3, 1099-NEC and 1099-MISC.

Every PDF from this module is a DRAFT worksheet. It is not an official form and is not for
filing. A self-printed Copy A is not scannable; file through IRS or SSA e-file or use official
forms. SSNs, TINs and addresses of employees or recipients are typed at PDF time and are NOT
saved in the company file.

Form setup (employer name, address, EIN, state ID and contact details) is saved in the records
group "tax_form_info".

Box formulas come from saved pay-run results and are stated here so a reviewer can check them:
- Box 1 wages = sum(gross) - sum(pretax) for the year.
- Box 2 federal income tax withheld = sum(income_tax).
- Box 3 Social Security wages = min(sum(fica_wages), Social Security wage base from tax_rules for
  the year). When tax_rules has no sourced wage base for the year, box 3 is not capped and a
  note says so. No wage base is invented.
- Box 4 Social Security tax withheld = sum(ss_employee).
- Box 5 Medicare wages and tips = sum(fica_wages).
- Box 6 Medicare tax withheld = sum(medicare_employee + additional_medicare).
- Box 15 = the employee's state when all results in the year are in one state; "MULTI" when the
  employee has results in more than one state, and then boxes 16 and 17 are left blank.
- Box 16 state wages = Box 1 (stated assumption; v1 runs payroll only for states with no wage
  income tax).
- Box 17 state income tax = sum(state_income_tax).

Boxes that v1 payroll does not track (tips, allocated tips, dependent care, nonqualified plans,
box 12 codes, box 13 checkboxes, box 14 other, local wages and local tax) are never shown as
zero. They are marked "not tracked in this version".

1099-NEC box 1a comes from saved vendor bill payments and paid-now expenses for vendors marked
1099 eligible. No threshold is applied here. Other boxes are not tracked and stay blank.
1099-MISC boxes are typed by the user because nothing in Aera classifies payments into those
boxes. Negative amounts and unknown box numbers are refused.
"""
import html
import io
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera.company_records import load_state, update_group
from aera.export import ExportDependencyError
from aera.party_book import list_parties
from aera.payroll_summary import PayrollSummaryError, saved_runs
from aera.tax_rules import MISSING, TaxRulesError, get_year
from aera.vendor_tax_store import VendorTaxError, list_entries, paid_by_vendor

GROUP = "tax_form_info"
CENT = Decimal("0.01")
_STATE = re.compile(r"^[A-Z]{2}$")

DRAFT_NOTICE = ("DRAFT worksheet, not an official form and not for filing. A self-printed Copy A "
                "is not scannable. File through IRS or SSA e-file (for example SSA Business "
                "Services Online or IRS IRIS) or use official forms. Review every figure before "
                "filing.")

LIMITS = ("Draft worksheet only: not an official form and not for filing.",
          "Self-printed Copy A is not scannable. Use e-file or official forms for filing.",
          "Employee or recipient SSN, TIN and address are typed at PDF time and are not saved.",
          "Figures come only from saved Aera records and the box formulas listed in the module "
          "docstring; boxes not tracked in this version are marked, not shown as zero.")

W2_TRACKED = (("1", "Wages, tips, other compensation"),
              ("2", "Federal income tax withheld"),
              ("3", "Social security wages"),
              ("4", "Social security tax withheld"),
              ("5", "Medicare wages and tips"),
              ("6", "Medicare tax withheld"),
              ("15", "State / Employer's state ID number"),
              ("16", "State wages, tips, etc."),
              ("17", "State income tax"))
W2_NOT_TRACKED = (("7", "Social security tips"),
                  ("8", "Allocated tips"),
                  ("10", "Dependent care benefits"),
                  ("11", "Nonqualified plans"),
                  ("12a-12d", "Code and amount entries"),
                  ("13", "Statutory employee, retirement plan, third-party sick pay checkboxes"),
                  ("14", "Other"),
                  ("14b", "Treasury Tipped Occupation Code(s)"),
                  ("18", "Local wages, tips, etc."),
                  ("19", "Local income tax"),
                  ("20", "Locality name"))

W3_TRACKED = (("1", "Wages, tips, other compensation"),
              ("2", "Federal income tax withheld"),
              ("3", "Social security wages"),
              ("4", "Social security tax withheld"),
              ("5", "Medicare wages and tips"),
              ("6", "Medicare tax withheld"),
              ("16", "State wages, tips, etc."),
              ("17", "State income tax"))
W3_NOT_TRACKED = (("a", "Control number"),
                  ("b", "Kind of payer"),
                  ("d", "Establishment number"),
                  ("h", "Other EIN used this year"),
                  ("7", "Social security tips"),
                  ("8", "Allocated tips"),
                  ("10", "Dependent care benefits"),
                  ("11", "Nonqualified plans"),
                  ("12a", "Deferred compensation"),
                  ("12b", "Code"),
                  ("13", "Checkboxes"),
                  ("14", "Other"),
                  ("18", "Local wages, tips, etc."),
                  ("19", "Local income tax"))

NEC_TRACKED = (("1a", "Nonemployee compensation"),)
NEC_NOT_TRACKED = (("1b", "Cash tips"),
                   ("1c", "TTOC (Treasury Tipped Occupation Code(s))"),
                   ("1d", "Overtime compensation"),
                   ("2", "Payer made direct sales totaling $5,000 or more of consumer products "
                         "to recipient for resale"),
                   ("3", "Excess golden parachute payments"),
                   ("4", "Federal income tax withheld"))
NEC_STATE = (("5", "State tax withheld"), ("6", "State/Payer's state no."), ("7", "State income"))

MISC_BOXES = (("1", "Rents"),
              ("2", "Royalties"),
              ("3", "Other income"),
              ("4", "Federal income tax withheld"),
              ("5", "Fishing boat proceeds"),
              ("6", "Medical and health care payments"),
              ("7", "Payer made direct sales of $5,000 or more"),
              ("8", "Substitute payments in lieu of dividends or interest"),
              ("9", "Crop insurance proceeds"),
              ("10", "Gross proceeds paid to an attorney"),
              ("11", "Fish purchased for resale"),
              ("12", "Section 409A deferrals"),
              ("13a", "Cash tips"),
              ("13b", "TTOC (Treasury Tipped Occupation Code(s))"),
              ("14", "Overtime compensation"),
              ("15", "Nonqualified deferred compensation"),
              ("16", "State tax withheld"),
              ("17", "State/Payer's state no."),
              ("18", "State income"))
_MISC_LABELS = dict(MISC_BOXES)
_MISC_TEXT_KEYS = ("13b", "17")
_MISC_KEYS = tuple(key for key, _label in MISC_BOXES)

_INFO = (("employer_name", "Employer name", 120, True),
         ("employer_address", "Employer address", 300, False),
         ("employer_ein", "Employer EIN", 20, True),
         ("state_id", "State ID number", 40, False),
         ("contact_name", "Contact name", 120, False),
         ("contact_phone", "Contact phone", 60, False),
         ("contact_email", "Contact email", 200, False))
_INFO_KEYS = tuple(key for key, _label, _limit, _required in _INFO)


class TaxFormError(ValueError):
    """Refused with a reason. Nothing was saved when this is raised."""


def _q(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _year(value):
    if isinstance(value, bool):
        raise TaxFormError("Year must be a whole number from 1900 to 2200.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise TaxFormError("Year must be a whole number from 1900 to 2200.") from None
    if str(value).strip() != str(number) or not 1900 <= number <= 2200:
        raise TaxFormError("Year must be a whole number from 1900 to 2200.")
    return number


def _text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise TaxFormError(f"{label} must be text.")
    clean = value.strip()
    if required and not clean:
        raise TaxFormError(f"{label} is required.")
    if len(clean) > limit:
        raise TaxFormError(f"{label} must be at most {limit} characters.")
    return clean


def _money(value, label):
    if isinstance(value, bool) or value is None:
        raise TaxFormError(f"{label} must be a money amount.")
    text = str(value).strip()
    if not text:
        raise TaxFormError(f"{label} must be a money amount.")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise TaxFormError(f"{label} must be a money amount.") from None
    if not number.is_finite() or number < 0:
        raise TaxFormError(f"{label} must be zero or positive.")
    return _q(number)


def _decimal(value, label):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise TaxFormError(f"{label} is not a valid amount.")
    return _q(value)


def _ein(value):
    text = _text(value, "Employer EIN", 20, required=True)
    digits = text.replace("-", "").replace(" ", "")
    if not re.fullmatch(r"\d{9}", digits):
        raise TaxFormError("Employer EIN must have 9 digits, for example 12-3456789.")
    return f"{digits[:2]}-{digits[2:]}"


def _clean_form_info(raw, *, require_all=False):
    if not isinstance(raw, dict):
        raise TaxFormError("Form setup has an unexpected shape.")
    unknown = sorted(set(raw) - set(_INFO_KEYS))
    if unknown:
        raise TaxFormError(f"Form setup has unknown fields: {', '.join(unknown)}.")
    if require_all and set(raw) != set(_INFO_KEYS):
        raise TaxFormError("Saved form setup has an unexpected shape.")
    clean = {}
    for key, label, limit, required in _INFO:
        clean[key] = _text(raw.get(key, ""), label, limit, required)
    clean["employer_ein"] = _ein(clean["employer_ein"])
    email = clean["contact_email"]
    if email and ("@" not in email or " " in email):
        raise TaxFormError("Contact email does not look like an address.")
    return clean


def load_form_info(store):
    """Saved form setup, or {} when nothing is saved yet. Raises TaxFormError on damaged data."""
    try:
        raw = load_state(store).get(GROUP)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise TaxFormError(f"Saved form setup could not be read: {error}") from None
    if raw in (None, {}, ""):
        return {}
    try:
        return _clean_form_info(raw, require_all=True)
    except TaxFormError as error:
        raise TaxFormError(f"Saved form setup could not be read: {error}") from None


def save_form_info(store, fields):
    """Save the form setup. Every field is validated first. Returns the saved record."""
    if not isinstance(fields, dict):
        raise TaxFormError("Form setup must be fields.")
    clean = _clean_form_info(fields)

    def mutate(current):
        return clean, clean

    return update_group(store, GROUP, dict, mutate)


def _runs(store):
    try:
        runs = saved_runs(store)
    except (PayrollSummaryError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise TaxFormError(f"Saved pay runs could not be read: {error}") from None
    # Reversed and replaced originals are archived out of pay_runs; this also protects older
    # files that still carry them. A reversal run itself is never counted in a form.
    return [run for run in runs
            if getattr(run, "status", "") not in ("reversed", "replaced")
            and getattr(run, "kind", "payroll") != "reversal"]


def _ss_wage_base(year, warnings):
    try:
        table = get_year(year)
    except TaxRulesError:
        warnings.append(f"No sourced Social Security wage base for {year}; Box 3 is not capped.")
        return None
    base = getattr(table, "ss_wage_base", MISSING)
    if base is MISSING or base is None:
        warnings.append(f"No sourced Social Security wage base for {year}; Box 3 is not capped.")
        return None
    if not isinstance(base, Decimal) or not base.is_finite() or base <= 0:
        warnings.append(f"No usable Social Security wage base for {year}; Box 3 is not capped.")
        return None
    return _q(base)


def w2_rows(store, year):
    """W-2 draft rows per employee from saved pay runs in the calendar year."""
    wanted = _year(year)
    buckets = {}
    for run in _runs(store):
        if run.pay_date.year != wanted:
            continue
        for result in run.results:
            bucket = buckets.setdefault(result.employee_id, {
                "name": result.name, "states": set(), "gross": Decimal("0.00"),
                "pretax": Decimal("0.00"), "fica_wages": Decimal("0.00"),
                "income_tax": Decimal("0.00"), "ss_employee": Decimal("0.00"),
                "medicare_employee": Decimal("0.00"), "additional_medicare": Decimal("0.00"),
                "state_income_tax": Decimal("0.00"), "runs": 0})
            bucket["name"] = result.name
            bucket["states"].add(result.state)
            bucket["runs"] += 1
            bucket["gross"] += _decimal(result.gross, "gross pay")
            bucket["pretax"] += _decimal(result.pretax, "pre-tax deductions")
            bucket["fica_wages"] += _decimal(result.fica_wages, "FICA wages")
            bucket["income_tax"] += _decimal(result.income_tax, "federal income tax")
            bucket["ss_employee"] += _decimal(result.ss_employee, "Social Security tax")
            bucket["medicare_employee"] += _decimal(result.medicare_employee, "Medicare tax")
            bucket["additional_medicare"] += _decimal(result.additional_medicare, "additional Medicare")
            bucket["state_income_tax"] += _decimal(result.state_income_tax, "state income tax")
    warnings = []
    cap = _ss_wage_base(wanted, warnings)
    rows = []
    for employee_id in sorted(buckets):
        bucket = buckets[employee_id]
        states = sorted(bucket["states"])
        multi = len(states) > 1
        state = "MULTI" if multi else (states[0] if states else "")
        box1 = _q(bucket["gross"] - bucket["pretax"])
        fica = _q(bucket["fica_wages"])
        box3 = _q(min(fica, cap)) if cap is not None else fica
        boxes = {"1": box1, "2": _q(bucket["income_tax"]), "3": box3,
                 "4": _q(bucket["ss_employee"]), "5": fica,
                 "6": _q(bucket["medicare_employee"] + bucket["additional_medicare"]),
                 "15": state, "16": None if multi else box1,
                 "17": None if multi else _q(bucket["state_income_tax"])}
        notes = []
        if multi:
            notes.append(f"Worked in more than one state ({', '.join(states)}); Box 15 shows MULTI "
                         "and Boxes 16 and 17 are left blank.")
        if cap is not None and fica > cap:
            notes.append("FICA wages exceed the Social Security wage base; Box 3 is capped.")
        rows.append({"employee_id": employee_id, "name": bucket["name"], "state": state,
                     "states": tuple(states), "boxes": boxes, "warnings": tuple(notes),
                     "run_count": bucket["runs"]})
    return {"year": wanted, "rows": rows, "ss_wage_base": cap, "warnings": tuple(warnings),
            "limits": LIMITS}


def w3_summary(store, year):
    """W-3 draft totals across the W-2 rows for the year."""
    data = w2_rows(store, year)
    rows = data["rows"]
    totals = {}
    for key in ("1", "2", "3", "4", "5", "6", "16", "17"):
        totals[key] = _q(sum((row["boxes"][key] for row in rows if row["boxes"].get(key) is not None),
                             Decimal("0.00")))
    warnings = list(data["warnings"])
    if any(row["state"] == "MULTI" for row in rows):
        warnings.append("One or more employees worked in more than one state; the state boxes "
                        "(16 and 17) leave those employees out of the totals.")
    return {"year": data["year"], "form_count": len(rows), "boxes": totals,
            "warnings": tuple(warnings), "limits": LIMITS}


def nec_rows(store, year):
    """1099-NEC draft rows for vendors marked 1099 eligible with a positive paid total."""
    wanted = _year(year)
    try:
        entries = {e["party_id"]: e for e in list_entries(store)}
        paid = paid_by_vendor(store, wanted)
        parties = [p for p in list_parties(store) if p.get("kind") == "vendor"]
    except (VendorTaxError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise TaxFormError(f"Vendor 1099 records could not be read: {error}") from None
    rows = []
    skipped_not_eligible = 0
    skipped_zero = 0
    for party in sorted(parties, key=lambda p: (str(p.get("name", "")).lower(), p.get("id", ""))):
        entry = entries.get(party["id"])
        if not (entry and entry.get("eligible_1099")):
            skipped_not_eligible += 1
            continue
        try:
            total = _money(paid.get(party["id"], Decimal("0.00")), "paid total")
        except TaxFormError as error:
            raise TaxFormError(f"{party.get('name', 'vendor')}: {error}") from None
        if total <= 0:
            skipped_zero += 1
            continue
        rows.append({"party_id": party["id"], "name": party.get("name", ""),
                     "address": party.get("address", ""), "box_1a": total})
    return {"year": wanted, "rows": rows, "skipped_not_eligible": skipped_not_eligible,
            "skipped_zero": skipped_zero, "limits": LIMITS}


def validate_misc_boxes(boxes):
    """Validate user-typed 1099-MISC boxes. Returns cleaned boxes, sorted by box order."""
    if not isinstance(boxes, dict):
        raise TaxFormError("1099-MISC boxes must be a mapping of box number to value.")
    clean = {}
    for key in boxes:
        if key not in _MISC_KEYS:
            raise TaxFormError(f"Unknown 1099-MISC box {key!r}.")
    for key in _MISC_KEYS:
        if key not in boxes:
            continue
        value = boxes[key]
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        label = f"Box {key} ({_MISC_LABELS[key]})"
        if key in _MISC_TEXT_KEYS:
            clean[key] = _text(value, label, 40)
        else:
            clean[key] = _money(value, label)
    if not clean:
        raise TaxFormError("Type at least one 1099-MISC box amount.")
    return {key: clean[key] for key in _MISC_KEYS if key in clean}


def _require():
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as error:
        raise ExportDependencyError("reportlab is required for PDF export") from error
    return colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _table(rows, styles, Paragraph, Table, TableStyle, colors):
    cell = lambda value: Paragraph(html.escape(str(value)), styles["BodyText"])
    table = Table([[cell(v) for v in row] for row in rows], repeatRows=1)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)]))
    return table


def _pdf(title, blocks, box_rows, untracked, warnings):
    colors, letter, getSampleStyleSheet, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle = _require()
    styles = getSampleStyleSheet()
    para = lambda text, style="BodyText": Paragraph(html.escape(str(text)).replace("\n", "<br/>"),
                                                   styles[style])
    story = [para(title, "Title"), para(DRAFT_NOTICE)]
    for heading, rows in blocks:
        story.append(Spacer(1, 8))
        story.append(para(heading, "Heading2"))
        story.append(_table(rows, styles, Paragraph, Table, TableStyle, colors))
    story.append(Spacer(1, 8))
    story.append(para("Boxes", "Heading2"))
    story.append(_table([["Box", "Description", "Value"]] + [list(row) for row in box_rows],
                        styles, Paragraph, Table, TableStyle, colors))
    if untracked:
        story.append(Spacer(1, 8))
        story.append(para("Boxes not tracked in this version", "Heading2"))
        story.append(_table([["Box", "Description", "Status"]] +
                            [[key, label, "not tracked in this version"] for key, label in untracked],
                            styles, Paragraph, Table, TableStyle, colors))
    story.append(Spacer(1, 8))
    story.append(para("Notes and limits", "Heading2"))
    for note in list(warnings) + list(LIMITS):
        story.append(para(f"- {note}"))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title=title).build(story)
    return buffer.getvalue()


def _employer_rows(info):
    contact = " ".join(part for part in (info.get("contact_name"), info.get("contact_phone"),
                                         info.get("contact_email")) if part) or "not entered"
    return [["Field", "Value"],
            ["Employer name", info["employer_name"]],
            ["Address", info.get("employer_address") or "not entered"],
            ["EIN", info["employer_ein"]],
            ["State ID", info.get("state_id") or "not entered"],
            ["Contact", contact]]


def _money_text(value):
    return f"{_q(value):.2f}"


def _typed(fields, spec, label):
    if fields is None:
        fields = {}
    if not isinstance(fields, dict):
        raise TaxFormError(f"{label} must be fields.")
    unknown = sorted(set(fields) - set(spec))
    if unknown:
        raise TaxFormError(f"{label} has unknown fields: {', '.join(unknown)}.")
    return {key: _text(fields.get(key, ""), spec[key][0], spec[key][1]) for key in spec}


def w2_pdf(form_info, row, employee_fields, year):
    """PDF bytes: W-2 draft worksheet for one employee row from w2_rows."""
    wanted = _year(year)
    info = _clean_form_info(form_info)
    if not isinstance(row, dict) or not isinstance(row.get("boxes"), dict):
        raise TaxFormError("W-2 draft needs one row from the W-2 rows.")
    boxes = row["boxes"]
    missing = [key for key, _label in W2_TRACKED if key not in boxes]
    if missing:
        raise TaxFormError(f"W-2 row is missing box {', '.join(missing)}.")
    typed = _typed(employee_fields, {"ssn": ("Employee SSN", 20),
                                     "address": ("Employee address", 300)}, "Employee fields")
    employee = [["Field", "Value"],
                ["Employee", f"{row.get('name', '')} ({row.get('employee_id', '')})"],
                ["SSN", typed["ssn"] or "not entered"],
                ["Address", typed["address"] or "not entered"]]
    rows = []
    for key, label in W2_TRACKED:
        value = boxes[key]
        if key == "15":
            shown = "MULTI (not filled)" if value == "MULTI" else (value or "not entered")
        elif value is None:
            shown = "not calculated (multiple states)"
        else:
            shown = _money_text(value)
        rows.append((key, label, shown))
    warnings = list(row.get("warnings", ()))
    warnings.append("Box 16 state wages is shown equal to Box 1. This version runs payroll only "
                    "for states with no wage income tax, so Box 17 is the saved state income tax.")
    warnings.append("Box 3 is capped at the sourced Social Security wage base for the year; when "
                    "no sourced base exists, Box 3 is not capped and the note says so.")
    title = f"Form W-2 draft worksheet - {wanted}"
    return _pdf(title, [("Employer", _employer_rows(info)), ("Employee", employee)], rows,
                W2_NOT_TRACKED, warnings)


def w3_pdf(form_info, summary, year):
    """PDF bytes: W-3 draft worksheet from w3_summary."""
    wanted = _year(year)
    info = _clean_form_info(form_info)
    if not isinstance(summary, dict) or not isinstance(summary.get("boxes"), dict):
        raise TaxFormError("W-3 draft needs the summary from w3_summary.")
    boxes = summary["boxes"]
    for key, _label in W3_TRACKED:
        if key not in boxes:
            raise TaxFormError(f"W-3 summary is missing box {key}.")
    form_count = summary.get("form_count")
    if isinstance(form_count, bool) or not isinstance(form_count, int) or form_count < 0:
        raise TaxFormError("W-3 summary has an invalid form count.")
    rows = [("c", "Total number of Forms W-2", str(form_count)),
            ("e", "Employer identification number (EIN)", info["employer_ein"]),
            ("f", "Employer's name", info["employer_name"]),
            ("g", "Employer's address and ZIP code", info.get("employer_address") or "not entered"),
            ("15", "State / Employer's state ID number", info.get("state_id") or "not entered")]
    rows += [(key, label, _money_text(boxes[key])) for key, label in W3_TRACKED]
    warnings = list(summary.get("warnings", ()))
    title = f"Form W-3 draft worksheet - {wanted}"
    return _pdf(title, [("Employer", _employer_rows(info))], rows, W3_NOT_TRACKED, warnings)


def nec_pdf(form_info, row, recipient_fields, year):
    """PDF bytes: 1099-NEC draft worksheet for one vendor row from nec_rows."""
    wanted = _year(year)
    info = _clean_form_info(form_info)
    if not isinstance(row, dict) or "box_1a" not in row:
        raise TaxFormError("1099-NEC draft needs one row from the 1099-NEC rows.")
    amount = _money(row["box_1a"], "Box 1a")
    typed = _typed(recipient_fields, {"recipient_name": ("Recipient name", 120),
                                      "recipient_address": ("Recipient address", 300),
                                      "tin": ("Recipient TIN", 20),
                                      "state": ("State", 20),
                                      "state_id": ("State/Payer's state no.", 40),
                                      "state_tax_withheld": ("State tax withheld", 40),
                                      "state_income": ("State income", 40)}, "Recipient fields")
    state = typed["state"].upper()
    if state and not _STATE.match(state):
        raise TaxFormError("State must be a two-letter code, for example TX.")
    state_tax = _money(typed["state_tax_withheld"], "State tax withheld") if typed["state_tax_withheld"] else None
    state_income = _money(typed["state_income"], "State income") if typed["state_income"] else None
    recipient_name = typed["recipient_name"] or str(row.get("name", ""))
    recipient = [["Field", "Value"],
                 ["Recipient", recipient_name or "not entered"],
                 ["Address", typed["recipient_address"] or "not entered"],
                 ["TIN", typed["tin"] or "not entered"],
                 ["State", state or "not entered"]]
    rows = [("1a", "Nonemployee compensation", _money_text(amount))]
    rows += [(key, label, "not tracked in this version") for key, label in NEC_NOT_TRACKED]
    rows += [("5", "State tax withheld", _money_text(state_tax) if state_tax is not None else "not entered"),
             ("6", "State/Payer's state no.", typed["state_id"] or "not entered"),
             ("7", "State income", _money_text(state_income) if state_income is not None else "not entered")]
    warnings = ["Box 1a comes from saved vendor bill payments and paid-now expenses for the year. "
                "No reporting threshold is applied here.",
                "Boxes 1b to 4 are not tracked in this version. Enter them on the official form if "
                "they apply."]
    title = f"Form 1099-NEC draft worksheet - {wanted}"
    return _pdf(title, [("Employer / payer", _employer_rows(info)), ("Recipient", recipient)],
                rows, (), warnings)


def misc_pdf(form_info, recipient_fields, boxes, state_fields, year):
    """PDF bytes: 1099-MISC draft worksheet with user-typed boxes."""
    wanted = _year(year)
    info = _clean_form_info(form_info)
    typed = _typed(recipient_fields, {"recipient_name": ("Recipient name", 120),
                                      "recipient_address": ("Recipient address", 300),
                                      "tin": ("Recipient TIN", 20)}, "Recipient fields")
    if not typed["recipient_name"]:
        raise TaxFormError("Recipient name is required for a 1099-MISC draft.")
    merged = dict(boxes) if isinstance(boxes, dict) else boxes
    if not isinstance(merged, dict):
        raise TaxFormError("1099-MISC boxes must be a mapping of box number to value.")
    if state_fields is not None:
        if not isinstance(state_fields, dict):
            raise TaxFormError("State fields must be a mapping of box number to value.")
        for key, value in state_fields.items():
            if key not in ("16", "17", "18"):
                raise TaxFormError(f"Unknown 1099-MISC state box {key!r}.")
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if key in merged and merged[key] not in (None, "") and str(merged[key]).strip() != str(value).strip():
                if validate_misc_boxes({key: merged[key]}) != validate_misc_boxes({key: value}):
                    raise TaxFormError(f"Box {key} was given twice with different values.")
            merged[key] = value
    clean = validate_misc_boxes(merged)
    recipient = [["Field", "Value"],
                 ["Recipient", typed["recipient_name"]],
                 ["Address", typed["recipient_address"] or "not entered"],
                 ["TIN", typed["tin"] or "not entered"]]
    rows = [(key, _MISC_LABELS[key],
             _money_text(clean[key]) if key not in _MISC_TEXT_KEYS else clean[key])
            for key in _MISC_KEYS if key in clean]
    warnings = ["Nothing in Aera classifies payments into 1099-MISC boxes. Every amount shown was "
                "typed by the user; check it against your records.",
                "Boxes you did not fill are left out of this worksheet."]
    title = f"Form 1099-MISC draft worksheet - {wanted}"
    return _pdf(title, [("Employer / payer", _employer_rows(info)), ("Recipient", recipient)],
                rows, (), warnings)
