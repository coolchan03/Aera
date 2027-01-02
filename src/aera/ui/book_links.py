"""Ties the worksheet screens to the books: reading account balances and job costs from posted entries,
and posting accrual releases and mileage reimbursements. No Qt here."""
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid5

from aera.ar_ap import APPLIED
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, services

POSTED_GROUP = "worksheet_posted"
POSTED_IDS = "worksheet_posted_ids"


def _chart(workspace):
    types, names, _cash = services.company_types(workspace)
    return types, names


def account_id(workspace, name):
    _types, names = _chart(workspace)
    for identity, label in names.items():
        if label.lower() == str(name).strip().lower():
            return identity
    raise ValueError(f"There is no account called {name!r}.")


def balance(workspace, name):
    """An account's balance from saved postings, shown positive for its normal side."""
    identity = account_id(workspace, name)
    types, _names = _chart(workspace)
    total = sum((Decimal(value) for p in entry_service.saved_postings(workspace)
                 for account, value in p["splits"] if account == identity), Decimal("0"))
    return -total if types[identity] in ("LIABILITY", "EQUITY", "INCOME") else total


def period_change(workspace, name, start=None, end=None, *, credit):
    """Credits (credit=True) or debits to an account dated start..end (all dates when not given), as a positive
    total. Closing entries count too, so name an account that only takes the owner's own money."""
    identity = account_id(workspace, name)
    total = Decimal("0")
    for posting in entry_service.saved_postings(workspace):
        day = posting.get("posted_on") or ""
        if (start and day < start) or (end and day > end):
            continue
        for account, value in posting["splits"]:
            value = Decimal(value)
            if account == identity and ((value < 0) if credit else (value > 0)):
                total += abs(value)
    return total


def job_costs(workspace):
    """(job, expense account, amount) from entries with a job set on them or [Job: name] in the description."""
    from aera.ui.report_view import posting_tags
    types, names = _chart(workspace)
    totals = {}
    for posting in services.tagged_postings(workspace):
        for line, (account, value) in enumerate(posting["splits"]):
            job = posting_tags(posting, line).get("job")
            if job and types.get(account) == "EXPENSE":
                key = (job, names[account])
                totals[key] = totals.get(key, Decimal("0")) + Decimal(value)
    return [(job, account, total) for (job, account), total in sorted(totals.items())]


def fund_amounts(workspace):
    """(fund id, amount) from entries with a fund set on them or [Fund: id] in the description: income adds to the
    fund, expense takes from it."""
    from aera.ui.report_view import posting_tags
    types, _names = _chart(workspace)
    totals = {}
    for posting in services.tagged_postings(workspace):
        for line, (account, value) in enumerate(posting["splits"]):
            fund = posting_tags(posting, line).get("fund")
            if fund and types.get(account) in ("INCOME", "EXPENSE"):
                totals[fund] = totals.get(fund, Decimal("0")) - Decimal(value)
    return sorted(totals.items())


def _documents(workspace):
    """Invoices and bills with their payments, credits and refunds, and the party's name."""
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    names = {p["id"]: p["name"] for p in services.list_parties(workspace)}
    documents = book.to_dict()["documents"] if book is not None else []
    return [dict(d, name=names.get(d["party"], d["party"])) for d in documents]


def owner_entries(workspace):
    """(customer, assessment or payment, date, amount, reference) from invoices and what was paid on them.
    Credit notes count as payments and refunds as assessments."""
    rows = []
    for d in _documents(workspace):
        if d["kind"] != "AR":
            continue
        rows.append((d["name"], "assessment", d["posted_on"], d["total"], d["id"]))
        rows += [(d["name"], "payment", when or d["posted_on"], amount, ref) for ref, amount, when in d["payments"]]
        rows += [(d["name"], "payment", d["posted_on"], amount, ref) for ref, amount in d["credits"]
                 if not ref.startswith(APPLIED)]
        rows += [(d["name"], "assessment", d["posted_on"], amount, ref) for ref, _paid, amount in d["refunds"]]
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    names = {p["id"]: p["name"] for p in services.list_parties(workspace)}
    for credit in (book.credit_sources("AR") if book is not None else []):
        if credit["deposit"]:
            continue  # its money is listed when it is used on an invoice
        name = names.get(credit["party"], credit["party"])
        rows.append((name, "payment", credit["on"], str(credit["amount"]), credit["id"]))
        if credit["cancelled_on"]:
            rows.append((name, "assessment", credit["cancelled_on"], str(credit["amount"]), credit["id"]))
        rows += [(name, "assessment", u["on"], str(u["amount"]), u["id"])
                 for u in book.credit_uses(credit["id"]) if not u["doc_id"]]
    return rows


def monthly_history(workspace, today=None):
    """(customer or vendor, YYYY-MM, total invoiced or billed). Every month from the party's first one up to
    last month (or the newest invoice or bill) is listed, with zero where there was none, so that an average
    of the rows is an average per month."""
    totals = {}
    for d in _documents(workspace):
        key = (d["name"], d["posted_on"][:7])
        totals[key] = totals.get(key, Decimal("0")) + Decimal(d["total"])
    if not totals:
        return []
    today = today or date.today()
    last_complete = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    end = max([last_complete] + [month for _name, month in totals])
    first = {}
    for name, month in totals:
        first[name] = min(month, first.get(name, month))
    rows = []
    for name, month in sorted(first.items()):
        year, number = int(month[:4]), int(month[5:])
        while month <= end:
            rows.append((name, month, totals.get((name, month), Decimal("0"))))
            year, number = (year + 1, 1) if number == 12 else (year, number + 1)
            month = f"{year:04d}-{number:02d}"
    return rows


def company_balances(workspace, names, credentials=None):
    """(company, account, debit-positive balance) for company files beside the open one. Being signed in here
    gives no access to another company: one with its own password or users needs credentials[company], a dict
    with "password" (the company password) and/or "username" and "user_password" for a user whose role may view.
    Credentials are used for this call only and never saved."""
    from pathlib import Path
    from aera import encryption, security
    from aera.storage import CompanyLocked
    here = Path(workspace.path)
    credentials = credentials or {}
    rows = []
    for name in names:
        stem = name[:-5] if name.lower().endswith(".aera") else name
        path = here.parent / f"{stem}.aera"
        if Path(stem).name != stem or not path.is_file():
            raise ValueError(f"There is no company file called {name!r} beside this one.")
        own = path.resolve() == here.resolve()
        given = credentials.get(stem) or {}
        engine = workspace.service.engine if workspace.service else None
        if own:
            other = workspace
        else:
            if encryption.is_encrypted(path):
                if not given.get("password"):
                    raise ValueError(f"{stem} has its own password; enter it to read its balances.")
                try:
                    other = services.open_company(path, engine, password=given["password"])
                except CompanyLocked:
                    raise ValueError(f"The password for {stem} is not right.") from None
            if security.user_count(CompanyStore(path)):
                if not given.get("username"):
                    raise ValueError(f"{stem} has its own users; sign in as one of them to read its balances.")
                try:
                    user = security.authenticate(CompanyStore(path), given["username"], given.get("user_password"))
                    security.require_permission(user["role"], "view")
                except security.SecurityError:
                    raise ValueError(f"The sign-in for {stem} is not right.") from None
            if not encryption.is_encrypted(path):
                other = services.open_company(path, engine)
        _types, accounts = _chart(other)
        totals = {}
        for posting in entry_service.saved_postings(other):
            for account, value in posting["splits"]:
                totals[account] = totals.get(account, Decimal("0")) + Decimal(value)
        rows += [(stem, accounts.get(a, a), total) for a, total in sorted(totals.items(),
                                                                          key=lambda i: accounts.get(i[0], i[0]))
                 if total]
    return rows


def already_posted(workspace, key):
    """True while the entry posted under this key is in the books: not voided and not deleted."""
    state = load_state(CompanyStore(workspace.path))
    if key not in (state.get(POSTED_GROUP) or []):
        return False
    command_id = (state.get(POSTED_IDS) or {}).get(key)
    if command_id is None:  # posted before the entry was recorded with its key
        return True
    saved = {p["command_id"] for p in entry_service.saved_postings(workspace)}
    return command_id in saved and str(uuid5(UUID(command_id), "reversal")) not in saved


def post_once(workspace, key, posted_on, description, debit_account, credit_account, amount):
    """Post debit/credit once per key. The key is recorded first, and removed again if posting is refused."""
    debit, credit = account_id(workspace, debit_account), account_id(workspace, credit_account)

    _post_command_once(workspace, key, entry_service.new_register_command(
        workspace, debit, credit, posted_on, description, amount, None))


def post_lines_once(workspace, key, posted_on, description, lines):
    """Post (account id, signed amount, memo) lines once per key."""
    _post_command_once(workspace, key, entry_service.new_split_command(workspace, posted_on, description, lines))


def _post_command_once(workspace, key, command):
    services.require(workspace, "post")
    store = CompanyStore(workspace.path)

    done = already_posted(workspace, key)

    def claim(current):
        if key in current and done:
            raise ValueError("That was already posted.")
        return [k for k in current if k != key] + [key], None

    update_group(store, POSTED_GROUP, list, claim)
    try:
        entry_service.post_command(workspace, command)
    except (ValueError, PermissionError):
        update_group(store, POSTED_GROUP, list, lambda current: ([k for k in current if k != key], None))
        raise
    update_group(store, POSTED_IDS, dict, lambda current: ({**current, key: command.command_id}, None))
