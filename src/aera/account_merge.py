"""Rules for merging one account into another, and moving every saved reference to it.

The native ledger moves the postings (aera._gnucash_worker). This module moves the company file's own
records: bank feed, rules, budgets, payroll accounts, links and the rest. The audit log and report snapshots
are history protected by hashes, so they are never rewritten.
"""
import json
from decimal import Decimal

# Accounts merge only within one family, so no statement total changes.
FAMILIES = (("ASSET", "BANK", "CASH"), ("LIABILITY", "CREDIT"), ("RECEIVABLE",), ("PAYABLE",), ("EQUITY",),
            ("INCOME",), ("EXPENSE",))
HISTORY = ("audit", "snapshots", "list_history")


def check_merge(accounts, source, target):
    """accounts: {id: native account details}. Raises ValueError with the reason a merge is refused."""
    if source == target:
        raise ValueError("Choose two different accounts to merge.")
    for identity in (source, target):
        if identity not in accounts or accounts[identity]["type"] == "ROOT":
            raise ValueError("The account to merge is not in this company.")
        if accounts[identity]["placeholder"]:
            raise ValueError("Group accounts cannot be merged. Move their accounts to another group instead.")
    if any(a["parent_id"] == source for a in accounts.values()):
        raise ValueError("The account has accounts under it. Move those first.")
    kinds = {accounts[source]["type"], accounts[target]["type"]}
    if not any(kinds <= set(family) for family in FAMILIES):
        raise ValueError(f"A {accounts[source]['type'].lower()} account cannot be merged into a "
                         f"{accounts[target]['type'].lower()} account: it would change the statements.")


def swap(value, source, target):
    if isinstance(value, str):
        return target if value == source else value
    if isinstance(value, list):
        return [swap(item, source, target) for item in value]
    if isinstance(value, dict):
        out = {key: swap(item, source, target) for key, item in value.items() if key != source}
        if source in value and target not in out:  # the account that stays keeps its own setting
            out[target] = swap(value[source], source, target)
        return out
    return value


def moved_records(text, source, target):
    """The records document with source replaced by target, checked by decoding it again."""
    from aera.records_store import decode_records, encode_records  # not needed by the native worker
    data = json.loads(text)
    chart = data.get("chart", {})
    chart["accounts"] = [a for a in chart.get("accounts", ()) if a["account_id"] != source]
    chart["cash_accounts"] = [a for a in chart.get("cash_accounts", ()) if a != source]
    data.get("list_status", {}).get("accounts", {}).pop(source, None)
    for group in data:
        if group not in HISTORY:
            data[group] = swap(data[group], source, target)
    for version in data.get("budgets", ()):
        totals = {}
        for account, period, amount in version["lines"]:
            totals[account, period] = totals.get((account, period), Decimal(0)) + Decimal(amount)
        version["lines"] = [[account, period, str(amount)] for (account, period), amount in totals.items()]
    return encode_records(decode_records(json.dumps(data)))
