"""Chart-of-accounts view logic: grouping, filtering, account history and refused account changes.

Pure functions over saved postings and an account-type map. Account names are optional; an
account without a name is shown by its id.
"""
from decimal import Decimal

from aera.dashboard import postings_to_splits

TYPE_ORDER = ("ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE")


class AccountChangeRefused(RuntimeError):
    """The open company cannot change accounts (no company, demo company, or no native engine)."""


def group_accounts(account_types, names, text=""):
    """Groups in fixed type order; accounts sorted by display name; filter on name or id."""
    needle = text.strip().lower()
    groups = []
    for kind in sorted(set(account_types.values()), key=lambda k: (TYPE_ORDER.index(k)
                       if k in TYPE_ORDER else len(TYPE_ORDER), k)):
        accounts = []
        for account_id, account_type in account_types.items():
            if account_type != kind:
                continue
            name = names.get(account_id) or account_id
            if needle and needle not in name.lower() and needle not in account_id.lower():
                continue
            accounts.append({"id": account_id, "name": name})
        if accounts:
            groups.append({"type": kind, "accounts": sorted(accounts, key=lambda a: a["name"].lower())})
    return groups


def account_history(postings, account_id):
    """Lines for one account in date order, with a running balance."""
    splits = [s for s in postings_to_splits(postings) if s.account == account_id]
    splits.sort(key=lambda s: (s.date, s.transaction_id))
    balance, lines = Decimal("0"), []
    for s in splits:
        balance += s.amount
        lines.append({"posted_on": s.date, "transaction_id": s.transaction_id,
                      "amount": s.amount, "balance": balance})
    return lines


def check_account_change(workspace, action):
    """Raise AccountChangeRefused unless this open company can change accounts through the native engine."""
    if workspace is None:
        raise AccountChangeRefused(f"Account {action} is not available: no company is open.")
    if workspace.demo:
        raise AccountChangeRefused(
            f"Account {action} is not available: accounts of the demo company cannot be changed.")
    if workspace.service is None:
        raise AccountChangeRefused(
            f"Account {action} is not available: no native engine is configured (AERA_GNUCASH_PYTHON).")
    if action not in ("create", "edit", "delete", "import", "merge"):
        raise AccountChangeRefused(f"Account {action} is not available: this operation is not implemented.")


def refuse_account_change(action):
    raise AccountChangeRefused(
        f"Account {action} is not available: no native engine is configured for this action.")
