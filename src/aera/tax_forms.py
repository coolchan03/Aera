"""2026 Form 941, 940, 944, W-2, W-3, 1099-NEC and 1096 from saved pay runs and vendor payments.

The PDFs in tax_form_pdfs/ are the official IRS 2026 editions (1099-NEC: Rev. December 2026),
downloaded from irs.gov on 2026-12-22; 1099-NEC's $2,000 threshold for payments made after 2025 is
from the Instructions for Forms 1099-MISC and 1099-NEC read the same day. Nothing is filed or sent.
W-2 Copy A, W-3 and 1096 printed from here are NOT acceptable to file on paper (the agencies require
their scannable red forms or electronic filing); use them as worksheets.

Limits: pre-tax deductions are treated as section 125 cafeteria-plan amounts (payroll does the same,
so 401(k) deferrals are not supported); tips, qualified overtime (W-2 codes TP and TT) and
third-party sick pay are not worked out; only approved pay runs count.
"""
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
import io
from pathlib import Path

from aera.amounts import plain
from aera.tax_rules import get_year
from aera.payroll_v1 import RETIREMENT_PLANS, ROTH_CODES, workers_on_12th

YEAR = 2026
ZERO = Decimal("0")
SS_RATE, MEDICARE_RATE, FUTA_RATE = Decimal("0.062"), Decimal("0.0145"), Decimal("0.006")
CREDIT_REDUCTION = {"CA": Decimal("0.015")}  # Schedule A (Form 940) 2026
NEC_THRESHOLD = Decimal("2000")
# Indexed from 2027 (Rev. Proc. 2026-35, as reported; confirm against the 1099 instructions).
NEC_THRESHOLDS = {2026: NEC_THRESHOLD, 2027: Decimal("2100")}
PDF_FOLDER = Path(__file__).resolve().parent / "tax_form_pdfs"


class TaxFormError(ValueError):
    pass


def _cents(value):
    return Decimal(value).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _lines(runs, year=YEAR, *, openings=False):
    """One row per employee payment in approved runs, in pay-date order, with the taxable wages
    under each wage base. Refused when the withholding disagrees with the wages paid in this file.
    openings=True also counts the wages recorded as paid before this file. Only the quarterly Form 941 does:
    an annual form would still be missing those wages and their tax, so it keeps refusing."""
    table = get_year(year)
    paid = defaultdict(lambda: ZERO)
    rows = []
    for run in sorted(runs, key=lambda r: (r.pay_date, r.run_id)):
        if run.status != "approved" or run.pay_date.year != year:
            continue
        for r in run.results:
            seen = paid[r.employee_id]
            wages = r.fica_wages
            prior_ss, prior_medicare, prior_futa = (
                max(seen, (recorded or ZERO) if openings else ZERO)
                for recorded in (r.prior_ss, r.prior_medicare, r.prior_futa))
            ss = max(ZERO, min(wages, table.ss_wage_base - prior_ss))
            futa = max(ZERO, min(wages, table.futa_wage_base - prior_futa))
            extra = (max(ZERO, prior_medicare + wages - table.additional_medicare_threshold)
                     - max(ZERO, prior_medicare - table.additional_medicare_threshold))
            for label, taxable, rate, withheld in (("social security", ss, SS_RATE, r.ss_employee),
                                                   ("FUTA", futa, FUTA_RATE, r.futa_employer)):
                # Opening totals were checked, with room for per-paycheck rounding, when they were entered.
                if not getattr(r, "opening", False) and abs(_cents(taxable * rate) - withheld) > Decimal("0.01"):
                    raise TaxFormError(
                        f"{r.name}, pay date {run.pay_date}: the {label} tax does not match the wages "
                        "recorded in this company file. Wages paid before the first pay run here are not "
                        "included, so this form cannot be worked out.")
            paid[r.employee_id] = max(seen, prior_medicare) + wages
            # Tips count against the wage base after other pay.
            tip = max(ZERO, ss - (wages - (getattr(r, "tips", None) or ZERO)))
            rows.append({"date": run.pay_date, "r": r, "ss": ss, "tips": tip, "futa": futa, "extra": extra})
    return rows


def _require(rows, what):
    if not rows:
        raise TaxFormError(f"There are no approved pay runs for {what}.")
    return rows


def _total(rows, attribute):
    return sum((getattr(row["r"], attribute) for row in rows), ZERO)


def _column(rows, key):
    return sum((row[key] for row in rows), ZERO)


def _federal(rows):
    """The wage and tax lines shared by Forms 941 and 944."""
    out = {"wages": _total(rows, "income_wages"), "withheld": _total(rows, "income_tax"),
           "ss_wages": _column(rows, "ss") - _column(rows, "tips"), "ss_tips": _column(rows, "tips"),
           "medicare_wages": _total(rows, "fica_wages"),
           "extra_wages": _column(rows, "extra")}
    out["ss_tax"] = _cents(out["ss_wages"] * 2 * SS_RATE)
    out["tips_tax"] = _cents(out["ss_tips"] * 2 * SS_RATE)
    out["medicare_tax"] = _cents(out["medicare_wages"] * 2 * MEDICARE_RATE)
    out["extra_tax"] = _cents(out["extra_wages"] * Decimal("0.009"))
    out["fica_tax"] = out["ss_tax"] + out["tips_tax"] + out["medicare_tax"] + out["extra_tax"]
    actual = sum((_total(rows, a) for a in ("ss_employee", "ss_employer", "medicare_employee",
                                            "medicare_employer", "additional_medicare")), ZERO)
    out["fractions"] = actual - out["fica_tax"]
    out["total"] = out["withheld"] + out["fica_tax"] + out["fractions"]
    return out


def _settle(total, deposits):
    deposits = _cents(deposits)
    if deposits < 0:
        raise TaxFormError("Deposits cannot be negative.")
    return deposits, max(ZERO, total - deposits), max(ZERO, deposits - total)


def form_941(runs, quarter, *, deposits=ZERO, employees_on_12th=None, year=YEAR):
    """Line values for one quarter. Line 1 defaults to the employees paid in the quarter's third month;
    correct it when the pay period including the 12th says otherwise."""
    if quarter not in (1, 2, 3, 4):
        raise TaxFormError("The quarter must be 1 to 4.")
    rows = _require([r for r in _lines(runs, year, openings=True) if (r["date"].month - 1) // 3 + 1 == quarter],
                    f"quarter {quarter} of {year}")
    f = _federal(rows)
    count = employees_on_12th
    if count is None and all(getattr(r["r"], "period", None) for r in rows):
        count = workers_on_12th([r["r"] for r in _lines(runs, year)], year, quarter * 3)
    if count is None:
        count = len({r["r"].employee_id for r in rows if r["date"].month == quarter * 3})
    deposits, due, over = _settle(f["total"], deposits)
    return {"1": count, "2": f["wages"], "3": f["withheld"], "5a": f["ss_wages"], "5a_tax": f["ss_tax"],
            "5b": f["ss_tips"], "5b_tax": f["tips_tax"],
            "5c": f["medicare_wages"], "5c_tax": f["medicare_tax"], "5d": f["extra_wages"],
            "5d_tax": f["extra_tax"], "5e": f["fica_tax"], "6": f["withheld"] + f["fica_tax"],
            "7": f["fractions"], "10": f["total"], "12": f["total"], "13": deposits, "14": due, "15a": over}


def schedule_b(runs, quarter):
    """Form 941 Schedule B: tax liability by pay date, adding up to line 12. Semiweekly depositors attach it."""
    rows = _require([r for r in _lines(runs, openings=True) if (r["date"].month - 1) // 3 + 1 == quarter],
                    f"quarter {quarter} of {YEAR}")
    days = {}
    for row in rows:
        r = row["r"]
        days[row["date"]] = days.get(row["date"], ZERO) + sum(
            (r.income_tax, r.ss_employee, r.ss_employer, r.medicare_employee, r.medicare_employer,
             r.additional_medicare), ZERO)
    return dict(sorted(days.items()))


def tip_credit(runs, year):
    """Worksheet for Form 8846, food and beverage tips: one row per tipped payment, (date, name, tips,
    creditable tips, employer social security and Medicare tax on them). Tips needed to bring other pay up to
    $5.15 an hour are not creditable. The last two are None when hours were not recorded."""
    table = get_year(year)
    rows = []
    for run in sorted(runs, key=lambda r: (r.pay_date, r.run_id)):
        if run.status != "approved" or run.pay_date.year != year:
            continue
        for r in run.results:
            if not getattr(r, "tips", None):
                continue
            if r.hours is None or r.prior_ss is None or r.prior_medicare is None:
                rows.append((run.pay_date, r.name, r.tips, None, None))
                continue
            needed = max(ZERO, _cents(r.hours * Decimal("5.15")) - (r.gross - r.tips))
            credit = max(ZERO, r.tips - needed)
            # Tips are taxed last against the social security wage base.
            room = max(ZERO, min(r.fica_wages, table.ss_wage_base - r.prior_ss) - (r.fica_wages - r.tips))
            tax = _cents(min(credit, room) * SS_RATE + credit * MEDICARE_RATE)
            rows.append((run.pay_date, r.name, r.tips, credit, tax))
    return rows


def w3_941_differences(runs):
    """W-3 totals against the four quarterly Forms 941 worked from the same pay runs: {name: difference}."""
    quarters = []
    for quarter in (1, 2, 3, 4):
        try:
            quarters.append(form_941(runs, quarter))
        except TaxFormError as error:
            if "no approved pay runs" not in str(error):
                raise
    w3 = form_w3(runs)
    pairs = {"federal income tax withheld": (w3["2"], "3"), "social security wages": (w3["3"], "5a"),
             "social security tips": (w3["7"], "5b"),
             "Medicare wages": (w3["5"], "5c")}
    return {name: annual - sum((q[line] for q in quarters), ZERO) for name, (annual, line) in pairs.items()}


def form_944(runs, *, deposits=ZERO):
    f = _federal(_require(_lines(runs), str(YEAR)))
    deposits, due, over = _settle(f["total"], deposits)
    return {"1": f["wages"], "2": f["withheld"], "4a": f["ss_wages"], "4a_tax": f["ss_tax"],
            "4b": f["ss_tips"], "4b_tax": f["tips_tax"],
            "4c": f["medicare_wages"], "4c_tax": f["medicare_tax"], "4d": f["extra_wages"],
            "4d_tax": f["extra_tax"], "4e": f["fica_tax"], "5": f["withheld"] + f["fica_tax"],
            "6": f["fractions"], "7": f["total"], "9": f["total"], "10": deposits, "11": due, "12a": over}


def form_940(runs, *, deposits=ZERO, credit_reduction_wages=None, year=YEAR):
    """Assumes state unemployment tax was paid in full and on time (lines 9 and 10 left blank)."""
    rows = _require(_lines(runs, year), str(year))
    payments, exempt = _total(rows, "gross"), _total(rows, "pretax") + _total(rows, "hsa")
    taxable = _column(rows, "futa")
    excess = payments - exempt - taxable
    if credit_reduction_wages is None:
        credit_reduction_wages = {state: sum((r["futa"] for r in rows if r["r"].state == state), ZERO)
                                  for state in CREDIT_REDUCTION if year == YEAR}
    reduction = sum((_cents(Decimal(amount) * CREDIT_REDUCTION[state])
                     for state, amount in credit_reduction_wages.items()), ZERO)
    tax = _cents(taxable * FUTA_RATE)
    # Line 9: every FUTA-taxable wage was left out of state unemployment, so no state credit is allowed.
    outside = {(r["r"].suta_status or "").lower().startswith("exempt") for r in rows if r["futa"]}
    if outside == {True, False}:
        raise TaxFormError("Some wages were exempt from state unemployment and some were not. Form 940 line 10 "
                           "needs its worksheet, which Aera does not work out.")
    no_credit = _cents(taxable * Decimal("0.054")) if outside == {True} else ZERO
    if no_credit:
        reduction = ZERO
    total = tax + no_credit + reduction
    deposits, due, over = _settle(total, deposits)
    return {"3": payments, "4": exempt, "5": excess, "6": exempt + excess, "7": taxable, "8": tax,
            "9": no_credit, "11": reduction, "12": total, "13": deposits, "14": due, "15a": over,
            "states": tuple(sorted({r["r"].state for r in rows}))}


def _w2(rows):
    wages = _total(rows, "fica_wages")
    states = {}
    for row in rows:
        result = row["r"]
        lines = getattr(result, "state_lines", None) or ((result.state, result.state_wages, result.state_income_tax),)
        for code, amount, withheld in lines:
            state_wages, tax = states.get(code, (ZERO, ZERO))
            states[code] = (state_wages + amount, tax + withheld)
    codes, other, localities = {}, {}, {}
    for row in rows:
        local = getattr(row["r"], "local_name", None)
        if local:
            wages, tax = localities.get(local, (ZERO, ZERO))
            localities[local] = (wages + row["r"].local_wages, tax + row["r"].local_tax)
    for row in rows:
        result = row["r"]
        if result.retirement:
            code = RETIREMENT_PLANS[result.retirement_plan][1]
            codes[code] = codes.get(code, ZERO) + result.retirement
        if result.roth:
            code = ROTH_CODES[result.retirement_plan]
            codes[code] = codes.get(code, ZERO) + result.roth
        if result.hsa or result.employer_hsa:
            codes["W"] = codes.get("W", ZERO) + result.hsa + result.employer_hsa
        if getattr(result, "tips", None):
            codes["TP"] = codes.get("TP", ZERO) + result.tips
        premium = getattr(result, "overtime_premium", None)
        if premium:
            codes["TT"] = codes.get("TT", ZERO) + premium
        for code, employee, _employer in getattr(result, "programs", ()):
            if employee:
                other[code] = other.get(code, ZERO) + employee
    return {"1": _total(rows, "income_wages"), "12": dict(sorted(codes.items())), "14": dict(sorted(other.items())),
            "local_rows": tuple((name, *amounts) for name, amounts in sorted(localities.items())), "12D": _total(rows, "retirement"), "16": _total(rows, "state_wages"), "2": _total(rows, "income_tax"), "3": _column(rows, "ss") - _column(rows, "tips"), "7": _column(rows, "tips"),
            "tip_codes": tuple(sorted({row["r"].tip_code for row in rows if getattr(row["r"], "tip_code", None)})),
            "4": _total(rows, "ss_employee"), "5": wages,
            "6": _total(rows, "medicare_employee") + _total(rows, "additional_medicare"),
            "17": _total(rows, "state_income_tax"),
            # Boxes 15-17, one row per state, so wages earned in one state are never reported under another.
            "state_rows": tuple((state, w, t) for state, (w, t) in states.items() if t)}


def form_w2(runs, employee_id, *, year=YEAR):
    rows = _require([r for r in _lines(runs, year) if r["r"].employee_id == employee_id],
                    f"employee {employee_id} in {year}")
    last = rows[-1]["r"]
    return dict(_w2(rows), employee_id=employee_id, name=last.name, state=last.state)


def employees_paid(runs, *, year=YEAR):
    """(employee id, name) for everyone paid by an approved run this year."""
    return sorted({(r["r"].employee_id, r["r"].name) for r in _lines(runs, year)})


def form_w3(runs):
    rows = _require(_lines(runs), str(YEAR))
    return dict(_w2(rows), count=len({r["r"].employee_id for r in rows}),
                states=tuple(sorted({r["r"].state for r in rows})))


def nec_totals(payments, flagged, year=YEAR, withheld=()):
    """payments: (vendor id, "YYYY-MM-DD", amount). Vendors marked for 1099 whose payments in the
    year reach the threshold. Card and third-party network payments must not be included."""
    if year not in NEC_THRESHOLDS:
        raise TaxFormError(f"Aera has no 1099 threshold for {year}.")
    threshold = NEC_THRESHOLDS[year]
    totals = defaultdict(lambda: ZERO)
    for vendor, day, amount in payments:
        if vendor in flagged and str(day).startswith(f"{year}-"):
            totals[vendor] += Decimal(amount)
    # A vendor tax was withheld from gets a 1099 whatever the total.
    return {vendor: total for vendor, total in totals.items() if total >= threshold or vendor in withheld}


# --- filling the official PDFs ------------------------------------------------------------------

def _ein(employer):
    missing = [k for k in ("ein", "name", "address", "city", "state", "zip")
               if not str(employer.get(k, "")).strip()]
    if missing:
        raise TaxFormError("Fill in the employer's " + ", ".join(missing) + " first.")
    digits = "".join(c for c in employer["ein"] if c.isdigit())
    if len(digits) != 9:
        raise TaxFormError("An employer identification number has nine digits.")
    return digits


def _cityline(who):
    return f"{who.get('city', '')}, {who.get('state', '')} {who.get('zip', '')}".strip(" ,")


def _block(who):
    return "\n".join((who.get("name", ""), who.get("address", ""), _cityline(who)))


def _fill(form, pages, text, checks=()):
    """text: field short name -> value. checks: (short name, on-state). Returns PDF bytes."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import BooleanObject, NameObject
    writer = PdfWriter()
    writer.append(PdfReader(str(PDF_FOLDER / f"{form}.pdf")), pages=list(pages))
    values = {f"{key}[0]": str(value) for key, value in text.items() if str(value) != ""}
    for page in writer.pages:
        writer.update_page_form_field_values(page, values, auto_regenerate=False)
        for annot in page.get("/Annots", []):
            annot = annot.get_object()
            name = str(annot.get("/T", ""))
            for short, state in checks:
                if name.startswith(f"{short}[") and state in annot.get("/AP", {}).get("/N", {}):
                    annot[NameObject("/V")] = NameObject(state)
                    annot[NameObject("/AS")] = NameObject(state)
    acro = writer._root_object.get("/AcroForm")
    if acro is not None:
        acro = acro.get_object()
        acro.pop(NameObject("/XFA"), None)  # otherwise some viewers ignore the filled values
        acro[NameObject("/NeedAppearances")] = BooleanObject(True)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _header(prefix, employer):
    ein = _ein(employer)
    values = (ein[:2], ein[2:], employer["name"], employer.get("trade_name", ""), employer["address"],
              employer["city"], employer["state"], employer["zip"])
    return {f"{prefix}{n}": v for n, v in enumerate(values, start=1)}


def _split(prefix, amounts):
    """{first field number: amount} -> dollar and cent fields."""
    out = {}
    for number, amount in amounts.items():
        if amount:
            dollars, cents = f"{_cents(amount):.2f}".split(".")
            out[f"{prefix}{number}"], out[f"{prefix}{number + 1}"] = dollars, cents
    return out


def pdf_941(form, employer, quarter):
    text = _header("f1_", employer)
    text["f1_12"] = form["1"]
    text.update(_split("f1_", {13: form["2"], 15: form["3"], 17: form["5a"], 19: form["5a_tax"], 21: form["5b"], 23: form["5b_tax"],
                               25: form["5c"], 27: form["5c_tax"], 29: form["5d"], 31: form["5d_tax"],
                               33: form["5e"], 37: form["6"], 39: form["7"], 45: form["10"],
                               49: form["12"], 51: form["13"], 53: form["14"], 55: form["15a"]}))
    return _fill("f941", (0, 1), text, checks=(("c1_1", f"/{quarter}"),))


def pdf_944(form, employer):
    text = _header("f1_", employer)
    text.update(_split("f1_", {12: form["1"], 14: form["2"], 16: form["4a"], 18: form["4a_tax"], 20: form["4b"], 22: form["4b_tax"],
                               24: form["4c"], 26: form["4c_tax"], 28: form["4d"], 30: form["4d_tax"],
                               32: form["4e"], 34: form["5"], 36: form["6"], 38: form["7"],
                               42: form["9"], 44: form["10"], 46: form["11"], 48: form["12a"]}))
    return _fill("f944", (0, 1), text)


def pdf_940(form, employer):
    text = _header("f1_", employer)
    if len(form["states"]) == 1:
        text["f1_12"], text["f1_13"] = form["states"][0][0], form["states"][0][1]
    text.update(_split("f1_", {14: form["3"], 16: form["4"], 18: form["5"], 20: form["6"],
                               22: form["7"], 24: form["8"], 26: form["9"], 30: form["11"], 32: form["12"],
                               34: form["13"], 36: form["14"], 38: form["15a"]}))
    checks = (("c1_8", "/1"),) if form["4"] else ()
    return _fill("f940", (0, 1), text, checks=checks)


def _money(value):
    return f"{_cents(value):.2f}" if value else ""


def pdf_w2(form, employer, employee):
    """Copies B, C and 2 for the employee (Copy A must be filed on the red form or electronically)."""
    missing = [k for k in ("ssn", "first", "last", "address", "city", "state", "zip")
               if not str(employee.get(k, "")).strip()]
    if missing:
        raise TaxFormError(f"Fill in {form['name']}'s " + ", ".join(missing) + " first.")
    _ein(employer)
    text = {"f2_01": employee["ssn"], "f2_02": employer["ein"], "f2_03": _block(employer),
            "f2_05": employee["first"], "f2_06": employee["last"],
            "f2_08": f"{employee['address']}\n{_cityline(employee)}",
            "f2_09": _money(form["1"]), "f2_10": _money(form["2"]), "f2_11": _money(form["3"]),
            "f2_12": _money(form["4"]), "f2_13": _money(form["5"]), "f2_14": _money(form["6"])}
    state_rows = form["state_rows"]
    if len(state_rows) > 2:
        raise TaxFormError("Tax was withheld for more than two states, which needs a second Form W-2. "
                           "Aera doesn't print that yet.")
    # The one employer state ID saved belongs to a single state, so it is left blank when there are two.
    for (state, wages, tax), (name, number, box16, box17) in zip(
            state_rows, (("f2_31", "f2_32", "f2_35", "f2_37"), ("f2_33", "f2_34", "f2_36", "f2_38"))):
        text.update({name: state, box16: _money(wages), box17: _money(tax),
                     number: employer.get("state_id", "") if len(state_rows) == 1 else ""})
    if len(form["12"]) > 4:
        raise TaxFormError("More than four box 12 codes need a second Form W-2, which Aera doesn't print yet.")
    for slot, (code, amount) in enumerate(form["12"].items()):  # boxes 12a to 12d
        text.update({f"f2_{20 + 2 * slot}": code, f"f2_{21 + 2 * slot}": _money(amount)})
    if form.get("7"):
        text["f2_15"] = _money(form["7"])
    for code, field in zip(form.get("tip_codes", ()), ("f2_29", "f2_30")):
        text[field] = code
    local_rows = form.get("local_rows", ())
    if len(local_rows) > 2:
        raise TaxFormError("More than two local taxes need a second Form W-2, which Aera doesn't print yet.")
    for (name, wages, tax), (box18, box19, box20) in zip(local_rows, (("f2_39", "f2_41", "f2_43"),
                                                                      ("f2_40", "f2_42", "f2_44"))):
        text.update({box18: _money(wages), box19: _money(tax), box20: name})
    if form.get("14"):
        text["f2_28"] = "\n".join(f"{code} {_money(amount)}" for code, amount in form["14"].items())
    plan = form["12D"] or any(code in ("D", "E", "S", "AA", "BB") for code in form["12"])  # box 13
    return _fill("fw2", (3, 5, 7), text, checks=(("c2_3", "/1"),) if plan else ())


_W2C_BOXES = {"1": ("f2_11", "f2_12"), "2": ("f2_13", "f2_14"), "3": ("f2_15", "f2_16"),
              "4": ("f2_17", "f2_18"), "5": ("f2_19", "f2_20"), "6": ("f2_21", "f2_22"), "7": ("f2_23", "f2_24")}


def w2c_changes(form, previous):
    """{box: (reported before, corrected)} for the boxes entered as reported that now differ."""
    changes = {}
    for box in _W2C_BOXES:
        raw = str(previous.get(box, "")).strip()
        if not raw:
            continue
        try:
            old = _cents(Decimal(raw))
        except ArithmeticError:
            raise TaxFormError(f"The amount previously reported in box {box} is not a number.") from None
        if old != _cents(form[box]):
            changes[box] = (old, _cents(form[box]))
    return changes


def pdf_w2c(form, employer, employee, previous):
    """Copies B, C and 2 of a W-2c. previous: box number -> amount reported before; only boxes whose
    amount differs from the figures now worked out are filled. Name and SSN corrections are not covered."""
    missing = [k for k in ("ssn", "first", "last", "address", "city", "state", "zip")
               if not str(employee.get(k, "")).strip()]
    if missing:
        raise TaxFormError(f"Fill in {form['name']}'s " + ", ".join(missing) + " first.")
    _ein(employer)
    text = {"f2_01": _block(employer), "f2_02": employer["ein"], "f2_03_Year": str(YEAR),
            "f2_04": employee["ssn"], "f2_07": employee["first"], "f2_08": employee["last"],
            "f2_10": f"{employee['address']}\n{_cityline(employee)}"}
    changes = w2c_changes(form, previous)
    for box, (old, new) in changes.items():
        text[_W2C_BOXES[box][0]], text[_W2C_BOXES[box][1]] = f"{old:.2f}", f"{new:.2f}"
    if not changes:
        raise TaxFormError("Enter what was previously reported; none of the boxes differs.")
    return _fill("fw2c", (3, 4, 6), text)


def form_945(withheld, deposits=ZERO):
    """Form 945 figures from the backup withholding recorded for the year (lines 2 to 6a)."""
    total, paid = _cents(sum(withheld.values(), ZERO)), _cents(deposits)
    if not total:
        raise TaxFormError(f"No backup withholding is recorded for {YEAR}.")
    return {"2": total, "3": total, "4": paid, "5": max(ZERO, total - paid), "6a": max(ZERO, paid - total)}


def pdf_945(values, employer):
    text = _header("f1_", employer)
    text.update(_split("f1_", {15: values["2"], 17: values["3"], 19: values["4"], 21: values["5"],
                               23: values["6a"]}))
    return _fill("f945", (0,), text)


def pdf_w4(employer, employee):
    """A blank 2026 W-4 with the names, address and employer filled in, for the employee to complete."""
    missing = [k for k in ("first", "last") if not str(employee.get(k, "")).strip()]
    if missing:
        raise TaxFormError("Fill in the employee's " + ", ".join(missing) + " name first.")
    _ein(employer)
    text = {"f1_01": employee["first"], "f1_02": employee["last"], "f1_03": employee.get("address", ""),
            "f1_04": _cityline(employee) if employee.get("city") else "", "f1_05": employee.get("ssn", ""),
            "f1_12": _block(employer).replace("\n", ", "), "f1_14": employer["ein"]}
    return _fill("fw4", (0, 1, 2, 3, 4), text)


def pdf_w9(vendor, requester):
    """A blank W-9 with the vendor's name and address and the requester, for the vendor to complete."""
    if not str(vendor.get("name", "")).strip():
        raise TaxFormError("The vendor needs a name.")
    text = {"f1_01": vendor["name"], "f1_07": vendor.get("address", ""),
            "f1_08": _cityline(vendor) if vendor.get("city") else "",
            "f1_09": _block(requester) if requester.get("name") else ""}
    return _fill("fw9", (0, 1, 2, 3, 4, 5), text)


def pdf_w3(form, employer):
    _ein(employer)
    text = {"f1_02": form["count"], "f1_04": employer["ein"], "f1_05": employer["name"],
            "f1_06": f"{employer['address']}\n{_cityline(employer)}",
            "f1_08": _money(form["1"]), "f1_09": _money(form["2"]), "f1_10": _money(form["3"]),
            "f1_11": _money(form["4"]), "f1_12": _money(form["5"]), "f1_13": _money(form["6"]),
            "f1_19": _money(form["12D"]), "f1_29": employer.get("contact", ""), "f1_30": employer.get("phone", ""),
            "f1_32": employer.get("email", "")}
    if form.get("7"):
        text["f1_14"] = _money(form["7"])
    if form["17"] and len(form["states"]) == 1:
        text.update({"f1_23": form["states"][0], "f1_24": employer.get("state_id", ""),
                     "f1_25": _money(form["16"]), "f1_26": _money(form["17"])})
    return _fill("fw3", (1,), text, checks=(("c1_1", "/1"), ("c1_2", "/1")))


NEC_MONEY_BOXES = {"cash_tips": "f2_21", "overtime": "f2_24", "golden_parachute": "f2_25",
                   "federal_withheld": "f2_26", "state_withheld": "f2_27", "state_income": "f2_31"}


def pdf_1099nec(amount, employer, payee, *, corrected=False):
    """Copy B for the recipient, optionally marked CORRECTED."""
    _ein(employer)
    missing = [k for k in ("name", "tin", "address", "city", "state", "zip") if not str(payee.get(k, "")).strip()]
    if missing:
        raise TaxFormError(f"Fill in {payee.get('name') or 'the vendor'}'s " + ", ".join(missing) + " first.")
    text = {"f2_1": str(YEAR), "f2_2": employer["name"], "f2_3": employer["address"], "f2_5": employer["city"],
            "f2_6": employer.get("phone", ""), "f2_7": employer["state"], "f2_9": employer["zip"],
            "f2_10": employer["ein"], "f2_11": payee["tin"], "f2_12": payee["name"],
            "f2_13": payee["address"], "f2_15": payee["city"], "f2_16": payee["state"], "f2_18": payee["zip"],
            "f2_20": _money(amount)}
    # Other boxes come from what was typed for the vendor: 1b-1d, 3 and 4-7.
    for key, field in NEC_MONEY_BOXES.items():
        value = str(payee.get(key, "")).strip()
        if value:
            try:
                number = Decimal(value)
            except ArithmeticError:
                raise TaxFormError(f"{payee['name']}: {key.replace('_', ' ')} is not an amount.") from None
            if not number.is_finite() or number < 0:
                raise TaxFormError(f"{payee['name']}: {key.replace('_', ' ')} cannot be negative.")
            text[field] = _money(number)
    for key, field in (("ttoc", "f2_22"), ("state_number", "f2_29")):
        if str(payee.get(key, "")).strip():
            text[field] = str(payee[key]).strip()
    checks = (("c2_1", "/2"),) if corrected else ()
    if str(payee.get("direct_sales", "")).strip().lower() in ("yes", "y", "true"):
        checks += (("c1_3", "/1"),)  # box 2: direct sales of $5,000 or more
    return _fill("f1099nec", (3,), text, checks=checks)


def pdf_1096(summary, employer):
    ein = _ein(employer)
    text = {"f1_1": employer["name"], "f1_2": employer["address"], "f1_4": employer["city"],
            "f1_5": employer["state"], "f1_7": employer["zip"], "f1_8": employer.get("contact", ""),
            "f1_9": employer.get("phone", ""), "f1_10": employer.get("email", ""),
            "f1_12": f"{ein[:2]}-{ein[2:]}", "f1_14": summary["count"], "f1_16": _money(summary["total"])}
    data = _fill("f1096", (1,), text)
    return _check_box_at(data, 214, 436)


def _check_box_at(data, x, y):
    """Tick the checkbox whose lower-left corner is at (x, y); Form 1096's boxes share one name."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(data)))
    for annot in writer.pages[0].get("/Annots", []):
        annot = annot.get_object()
        rect = annot.get("/Rect")
        if abs(float(rect[0]) - x) <= 3 and abs(float(rect[1]) - y) <= 3:
            for state in annot["/AP"]["/N"]:
                if state != "/Off":
                    annot[NameObject("/V")] = NameObject(state)
                    annot[NameObject("/AS")] = NameObject(state)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def form_w3c(runs, previous):
    """Totals of the W-2c forms to send. previous: employee id -> {box: amount reported before}."""
    totals, count = {}, 0
    for identity, _name in employees_paid(runs):
        changes = w2c_changes(form_w2(runs, identity), previous.get(identity, {}))
        count += bool(changes)
        for box, (old, new) in changes.items():
            before = totals.get(box, (ZERO, ZERO))
            totals[box] = (before[0] + old, before[1] + new)
    if not count:
        raise TaxFormError("No employee has a corrected W-2. Enter what was reported under each employee first.")
    out = {"count": count}
    for box in sorted(totals):
        out[f"{box} reported"], out[f"{box} corrected"] = totals[box]
    return out


def pdf_w3c(form, employer):
    """A worksheet for the official red W-3c, which goes to the SSA with Copy A of the W-2c forms."""
    _ein(employer)
    text = {"f1_01": str(YEAR), "f1_02": "2", "f1_03": _block(employer).replace("\n", ", "),
            "f1_04": form["count"], "f1_05": employer["ein"], "f1_07": employer.get("state_id", ""),
            "f1_50": employer.get("contact", ""), "f1_51": employer.get("phone", ""),
            "f1_53": employer.get("email", "")}
    for number, box in enumerate("1234567"):
        if f"{box} reported" in form:
            text[f"f1_{11 + 2 * number}"] = f"{form[f'{box} reported']:.2f}"
            text[f"f1_{12 + 2 * number}"] = f"{form[f'{box} corrected']:.2f}"
    return _fill("fw3c", (1,), text, checks=(("c1_1", "/1"), ("c1_2", "/1")))


# Form 941-X line -> (Form 941 line, tax rate on the difference; None copies column 3; "" has no tax)
_941X_LINES = {"6": ("2", ""), "7": ("3", None), "8": ("5a", Decimal("0.124")), "12": ("5c", Decimal("0.029")),
               "13": ("5d", Decimal("0.009")), "15": ("7", None)}
_941X_FIELDS = {"6": 2, "7": 8, "8": 16, "12": 48, "13": 56, "15": 72}


def form_941x(runs, quarter, filed):
    """Corrections to a filed 2026 Form 941: the quarter as now worked out against what was reported.

    filed: Form 941 line -> amount reported, for lines 2, 3, 5a, 5c, 5d and 7. All must be given."""
    now = form_941(runs, quarter)
    out, total = {}, ZERO
    for line, (source, rate) in _941X_LINES.items():
        raw = plain(filed.get(source, ""))
        if not raw:
            raise TaxFormError(f"Enter what Form 941 line {source} reported for quarter {quarter} "
                               "(0 when it was blank).")
        try:
            old = _cents(Decimal(raw))
        except ArithmeticError:
            raise TaxFormError(f"The amount reported on Form 941 line {source} is not a number.") from None
        new = _cents(now[source])
        if new == old:
            continue
        out[f"{line} corrected"], out[f"{line} reported"], out[f"{line} difference"] = new, old, new - old
        if rate != "":
            tax = new - old if rate is None else _cents((new - old) * rate)
            out[f"{line} tax"] = tax
            total += tax
    if not out:
        raise TaxFormError(f"Quarter {quarter} matches what was reported; there is nothing to correct.")
    out["23"] = out["27"] = total
    return out


def pdf_941x(form, employer, quarter, *, discovered, explanation):
    """The form with its figures. The process (lines 1 and 2), certifications (3 to 5), lines 41 and 42 and
    the signature are left for the person filing: they state facts this company file does not hold."""
    try:
        found = date.fromisoformat(str(discovered).strip())
    except ValueError:
        raise TaxFormError("Enter the date the errors were found as YYYY-MM-DD.") from None
    if not str(explanation).strip():
        raise TaxFormError("Line 43 needs an explanation of how the corrections were worked out.")
    text = _header("f1_", employer)
    text.update({"f1_12": str(YEAR), "f2_1": quarter, "f1_13": f"{found.month:02d}",
                 "f1_14": f"{found.day:02d}", "f1_15": found.year, "f5_1": str(explanation).strip()})

    def amount(prefix, number, value):
        dollars, cents = f"{value:.2f}".split(".")
        text[f"{prefix}{number}"], text[f"{prefix}{number + 1}"] = dollars, cents

    for line, first in _941X_FIELDS.items():
        for offset, column in enumerate(("corrected", "reported", "difference", "tax")):
            if f"{line} {column}" in form:
                amount("f2_", first + 2 * offset, form[f"{line} {column}"])
    amount("f3_", 9, form["23"])
    amount("f3_", 51, form["27"])
    return _fill("f941x", (0, 1, 2, 3, 4), text, checks=(("c1_1", "/1"), ("c1_2", f"/{quarter}")))
