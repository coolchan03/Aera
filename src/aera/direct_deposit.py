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


def _record_int(record, start, end, label):
    text = record[start:end]
    if not text.isascii() or not text.isdigit():
        raise DirectDepositError(f"Direct deposit file check failed: {label} is not numeric.")
    return int(text)


def validate_nacha(text):
    """Check a generated NACHA PPD credit file field by field and return its control totals.

    This is Aera's own structural self-check, not a bank certification. It checks 94-character records,
    blocks of ten, PPD credit entry codes, routing check digits, entry counts, hashes and debit/credit
    totals. Raises DirectDepositError on the first mismatch.
    """
    if not isinstance(text, str) or not text:
        raise DirectDepositError("Direct deposit file check failed: the file is empty.")
    lines = text.split("\r\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        raise DirectDepositError("Direct deposit file check failed: the file is empty.")
    if len(lines) % 10:
        raise DirectDepositError("Direct deposit file check failed: records are not in blocks of ten.")
    bad = next((number for number, line in enumerate(lines, 1) if len(line) != 94), None)
    if bad is not None:
        raise DirectDepositError(f"Direct deposit file check failed: record {bad} is not 94 characters.")
    header = lines[0]
    if not header.startswith("101 ") or header[34:40] != "094101":
        raise DirectDepositError("Direct deposit file check failed: bad file header.")
    if not routing_ok(header[4:13]):
        raise DirectDepositError("Direct deposit file check failed: bad immediate destination routing number.")
    if not (header[23:33].isascii() and header[23:33].isdigit()):
        raise DirectDepositError("Direct deposit file check failed: bad file creation date and time.")
    index, batches, entry_count, entry_hash, debit_total, credit_total = 1, 0, 0, 0, 0, 0
    while index < len(lines) and lines[index][0] == "5":
        batch_header = lines[index]
        if batch_header[1:4] != "220" or batch_header[50:53] != "PPD":
            raise DirectDepositError("Direct deposit file check failed: only PPD credit batches are supported.")
        company = batch_header[40:50]
        origin = batch_header[79:87]
        batch_number = batch_header[87:94]
        index += 1
        entries = []
        batch_hash = batch_credit = 0
        while index < len(lines) and lines[index][0] == "6":
            entry = lines[index]
            if entry[1:3] not in ("22", "32"):
                raise DirectDepositError("Direct deposit file check failed: entry is not a checking or savings credit.")
            routing = entry[3:12]
            if not routing_ok(routing):
                raise DirectDepositError("Direct deposit file check failed: bad entry routing number.")
            if not entry[12:29].strip():
                raise DirectDepositError("Direct deposit file check failed: entry has no account number.")
            amount = _record_int(entry, 29, 39, "entry amount")
            if amount <= 0:
                raise DirectDepositError("Direct deposit file check failed: entry amount must be more than zero.")
            batch_hash += int(routing[:8])
            batch_credit += amount
            entries.append(entry)
            index += 1
        if not entries:
            raise DirectDepositError("Direct deposit file check failed: a batch has no entries.")
        if index >= len(lines) or lines[index][0] != "8":
            raise DirectDepositError("Direct deposit file check failed: a batch has no control record.")
        control = lines[index]
        if (control[1:4] != "220" or _record_int(control, 4, 10, "batch entry count") != len(entries)
                or _record_int(control, 10, 20, "batch entry hash") != batch_hash % 10 ** 10
                or _record_int(control, 20, 32, "batch debit total") != 0
                or _record_int(control, 32, 44, "batch credit total") != batch_credit
                or control[44:54] != company or control[79:87] != origin or control[87:94] != batch_number):
            raise DirectDepositError("Direct deposit file check failed: batch control totals do not match the entries.")
        index += 1
        batches += 1
        entry_count += len(entries)
        entry_hash += batch_hash
        credit_total += batch_credit
    if index >= len(lines) or not lines[index].startswith("9") or lines[index] == "9" * 94:
        raise DirectDepositError("Direct deposit file check failed: no file control record.")
    control = lines[index]
    index += 1
    if any(line != "9" * 94 for line in lines[index:]):
        raise DirectDepositError("Direct deposit file check failed: bad padding after the file control record.")
    if (control == "9" * 94 or _record_int(control, 1, 7, "file batch count") != batches
            or _record_int(control, 7, 13, "file block count") != len(lines) // 10
            or _record_int(control, 13, 21, "file entry count") != entry_count
            or _record_int(control, 21, 31, "file entry hash") != entry_hash % 10 ** 10
            or _record_int(control, 31, 43, "file debit total") != debit_total
            or _record_int(control, 43, 55, "file credit total") != credit_total):
        raise DirectDepositError("Direct deposit file check failed: file control totals do not match the batches.")
    return {"batches": batches, "entries": entry_count, "credit_cents": credit_total,
            "debit_cents": debit_total, "blocks": len(lines) // 10}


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
    text = "\r\n".join(lines) + "\r\n"
    validate_nacha(text)
    return text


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
