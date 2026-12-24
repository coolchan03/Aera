"""Direct deposit: a NACHA file (PPD credits) for one approved pay run, to upload at the employer's bank.

The layout is the standard 94-character ACH record format, checked position by position against East West Bank's
NACHA import specification (March 2026). No bank has accepted a file from here yet: banks differ
on the company ID, on whether they want an offsetting debit, and on test files. Nothing is sent and nothing is posted.
"""
from datetime import date, datetime
from decimal import Decimal

from aera.company_records import load_state, update_group
from aera.storage import CompanyStore

GROUP = "direct_deposit"
SETTINGS = (("bank_name", "Your bank's name"), ("bank_routing", "Your bank's routing number"),
            ("company_id", "Company ID from your bank (10 characters)"), ("company_name", "Company name"),
            ("origin", "Immediate origin, if your bank gives a separate one"))
_CREDIT = {"checking": "22", "savings": "32"}


class DirectDepositError(ValueError):
    pass


def routing_ok(number):
    """The ABA check digit: 3, 7, 1 weights must add up to a multiple of 10."""
    text = str(number)
    return (len(text) == 9 and text.isascii() and text.isdigit() and text != "0" * 9
            and sum(int(d) * w for d, w in zip(text, (3, 7, 1) * 3)) % 10 == 0)


def _text(value, width):
    clean = "".join(c if " " <= c <= "~" else "?" for c in str(value).upper())
    return clean[:width].ljust(width)


def _number(value, width):
    text = str(value)
    if len(text) > width:
        raise DirectDepositError("An amount or count is too large for a direct deposit file.")
    return text.zfill(width)


def nacha_file(settings, payments, pay_date, *, created, modifier="A"):
    """payments: (employee id, name, routing, account, "checking" or "savings", amount). Returns the file's text."""
    values = {key: str(settings.get(key, "")).strip() for key, _label in SETTINGS}
    missing = [label for key, label in SETTINGS if not values[key] and key != "origin"]
    if missing:
        raise DirectDepositError("Fill in: " + ", ".join(missing) + ".")
    if not routing_ok(values["bank_routing"]):
        raise DirectDepositError("Your bank's routing number is not valid.")
    if len(values["company_id"]) > 10:
        raise DirectDepositError("The company ID has at most 10 characters.")
    if len(values["origin"]) > 10:
        raise DirectDepositError("The immediate origin has at most 10 characters.")
    if pay_date.weekday() > 4:
        raise DirectDepositError("The pay date is on a weekend; banks settle direct deposits on business days.")
    if not payments:
        raise DirectDepositError("Nobody in this run has bank details.")
    origin, company = values["bank_routing"][:8], _text(values["company_id"], 10)
    entries, hashed, cents = [], 0, 0
    for sequence, (identity, name, routing, account, kind, amount) in enumerate(payments, 1):
        routing, account = str(routing).strip(), str(account).strip()
        if not routing_ok(routing):
            raise DirectDepositError(f"{name}: the bank routing number is not valid.")
        if not account or len(account) > 17 or not account.isascii() or not account.replace("-", "").isalnum():
            raise DirectDepositError(f"{name}: the bank account number is not valid.")
        code = _CREDIT.get(str(kind).strip().lower())
        if code is None:
            raise DirectDepositError(f"{name}: the account type must be checking or savings.")
        value = Decimal(amount) * 100
        if value <= 0 or value != value.to_integral_value():
            raise DirectDepositError(f"{name}: the net pay must be more than zero, in whole cents.")
        hashed += int(routing[:8])
        cents += int(value)
        entries.append("6" + code + routing + account.ljust(17) + _number(int(value), 10) + _text(identity, 15)
                       + _text(name, 22) + "  0" + origin + _number(sequence, 7))
    entry_hash = _number(hashed % 10 ** 10, 10)
    totals = entry_hash + "0" * 12 + _number(cents, 12)
    lines = ["101 " + values["bank_routing"] + _text(values["origin"].rjust(10) if values["origin"] else company, 10)
             + created.strftime("%y%m%d%H%M") + modifier + "094101"
             + _text(values["bank_name"], 23) + _text(values["company_name"], 23) + " " * 8,
             "5220" + _text(values["company_name"], 16) + " " * 20 + company + "PPD" + _text("PAYROLL", 10)
             + pay_date.strftime("%y%m%d") * 2 + "   1" + origin + "0000001",
             *entries,
             "8220" + _number(len(entries), 6) + totals + company + " " * 25 + origin + "0000001"]
    blocks = -(-(len(lines) + 1) // 10)
    lines.append("9000001" + _number(blocks, 6) + _number(len(entries), 8) + totals + " " * 39)
    lines += ["9" * 94] * (blocks * 10 - len(lines))
    return "\r\n".join(lines) + "\r\n"


def read(workspace):
    """{"settings": {...}, "files": {run id: time the file was made}}"""
    saved = load_state(CompanyStore(workspace.path)).get(GROUP) or {}
    return {"settings": dict(saved.get("settings", {})), "files": dict(saved.get("files", {}))}


def make_file(workspace, run_id, settings, *, again=False, now=None):
    """(file text, names left out because they have no bank details). Remembers the settings and that this run
    has a file; a second file for the same run needs again=True, because uploading both would pay people twice."""
    from aera.payroll_run_store import load_pay_runs
    from aera.ui import services
    from aera.ui.worksheet_logic import FIELDS
    services.require(workspace, "payroll")
    services.require(workspace, "export")
    store = CompanyStore(workspace.path)
    run = next((r for r in load_pay_runs(store) if r.run_id == run_id), None)
    if run is None:
        raise DirectDepositError("Select a pay run first.")
    if run.status != "approved":
        raise DirectDepositError(f"Only an approved run can be paid; this run is {run.status}.")
    made = read(workspace)["files"].get(run_id)
    if made and not again:
        raise DirectDepositError(f"A file for {run_id} was already made on {made[:10]}. Uploading a second one would "
                                 "pay everyone twice. Choose to make it again only if the first was never used.")
    keys = [key for key, _label in FIELDS]
    people = {row[0]: dict(zip(keys, row))
              for row in (load_state(store).get("employees_pay") or {}).get("employees", [])}
    payments, left_out = [], []
    for result in run.results:
        person = people.get(result.employee_id, {})
        if result.net_pay > 0 and str(person.get("bank_account", "")).strip():
            payments.append((result.employee_id, result.name, person.get("bank_routing", ""), person["bank_account"],
                             person.get("bank_type", "") or "checking", result.net_pay))
        elif result.net_pay > 0:
            left_out.append(result.name)
    moment = now or datetime.now()
    text = nacha_file(settings, payments, run.pay_date, created=moment)
    kept = {key: str(settings.get(key, "")).strip() for key, _label in SETTINGS}
    update_group(store, GROUP, dict, lambda saved: (
        {**saved, "settings": kept, "files": {**saved.get("files", {}), run_id: moment.isoformat(timespec="minutes")}},
        None))
    return text, left_out


def told(left_out):
    return ("Direct deposit file made. Upload it at your bank, and ask them to check a first file as a test."
            + (f" Not in the file, no bank details: {', '.join(left_out)}." if left_out else ""))
