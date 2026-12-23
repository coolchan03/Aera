"""Ties the worksheet screens to the books: reading account balances and job costs from posted entries,
and posting accrual releases and mileage reimbursements. No Qt here."""
import re
from decimal import Decimal

from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, services

_FUND = re.compile(r"\[fund:\s*([^\]]+?)\s*\]", re.IGNORECASE)
_JOB = re.compile(r"\[job:\s*([^\]]+?)\s*\]", re.IGNORECASE)
POSTED_GROUP = "worksheet_posted"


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


def job_costs(workspace):
    """(job, expense account, amount) from entries whose description contains [Job: name]."""
    types, names = _chart(workspace)
    totals = {}
    for posting in entry_service.saved_postings(workspace):
        found = _JOB.search(posting["description"] or "")
        if not found:
            continue
        for account, value in posting["splits"]:
            if types.get(account) == "EXPENSE":
                key = (found.group(1), names[account])
                totals[key] = totals.get(key, Decimal("0")) + Decimal(value)
    return [(job, account, total) for (job, account), total in sorted(totals.items())]


def fund_amounts(workspace):
    """(fund id, amount) from entries tagged [Fund: id]: income adds to the fund, expense takes from it."""
    types, _names = _chart(workspace)
    totals = {}
    for posting in entry_service.saved_postings(workspace):
        found = _FUND.search(posting["description"] or "")
        if not found:
            continue
        for account, value in posting["splits"]:
            if types.get(account) in ("INCOME", "EXPENSE"):
                totals[found.group(1)] = totals.get(found.group(1), Decimal("0")) - Decimal(value)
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
        rows += [(d["name"], "payment", d["posted_on"], amount, ref) for ref, amount in d["credits"]]
        rows += [(d["name"], "assessment", d["posted_on"], amount, ref) for ref, _paid, amount in d["refunds"]]
    return rows


def monthly_history(workspace):
    """(customer or vendor, YYYY-MM, total invoiced or billed)."""
    totals = {}
    for d in _documents(workspace):
        key = (d["name"], d["posted_on"][:7])
        totals[key] = totals.get(key, Decimal("0")) + Decimal(d["total"])
    return [(name, month, total) for (name, month), total in sorted(totals.items())]


def company_balances(workspace, names):
    """(company, account, debit-positive balance) for company files beside the open one. A company with its
    own sign-in or password is refused: being signed in here does not give access to it."""
    from pathlib import Path
    from aera import encryption, security
    here = Path(workspace.path)
    rows = []
    for name in names:
        stem = name[:-5] if name.lower().endswith(".aera") else name
        path = here.parent / f"{stem}.aera"
        if Path(stem).name != stem or not path.is_file():
            raise ValueError(f"There is no company file called {name!r} beside this one.")
        own = path.resolve() == here.resolve()
        if not own and (encryption.is_encrypted(path) or security.user_count(CompanyStore(path))):
            raise ValueError(f"{stem} has its own sign-in or password; enter its balances by hand.")
        other = workspace if own else services.open_company(path, workspace.service.engine if workspace.service else None)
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
    return key in (load_state(CompanyStore(workspace.path)).get(POSTED_GROUP) or [])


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

    def claim(current):
        if key in current:
            raise ValueError("That was already posted.")
        return list(current) + [key], None

    update_group(store, POSTED_GROUP, list, claim)
    try:
        entry_service.post_command(workspace, command)
    except (ValueError, PermissionError):
        update_group(store, POSTED_GROUP, list, lambda current: ([k for k in current if k != key], None))
        raise
