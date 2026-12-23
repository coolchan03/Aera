"""Ties the worksheet screens to the books: reading account balances and job costs from posted entries,
and posting accrual releases and mileage reimbursements. No Qt here."""
import re
from decimal import Decimal

from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, services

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
