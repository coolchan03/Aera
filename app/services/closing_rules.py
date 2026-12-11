"""Closing-rule checks (redesign spec 19). Draft.

A closing rule names the source accounts that get closed out, the equity
account that receives the result, and how often it runs. This module checks
a rule against the account types the caller supplies. It never posts a
journal entry. It does not yet guard against sweeping every equity account
into retained earnings; that check is still to write.
"""

from dataclasses import dataclass, field

FREQUENCIES = ("monthly", "quarterly", "yearly")

# Account types a closing rule may take as a source (temporary accounts).
SOURCE_TYPES = {"income", "expense", "other_income", "other_expense", "temporary_equity"}
# Destination must be a permanent equity account.
DESTINATION_TYPES = {"equity"}


@dataclass
class ClosingRule:
    sources: list = field(default_factory=list)
    destination: str = ""
    frequency: str = ""
    closing_date: str = ""  # ISO date, e.g. "2026-12-31"
    approver: str = ""  # who must approve; blank means no approval needed


def check_rule(rule: ClosingRule, account_types: dict) -> list:
    """Return a list of problems; an empty list means the rule is usable."""
    problems = []
    if not rule.sources:
        problems.append("Pick at least one source account.")
    for acct in rule.sources:
        kind = account_types.get(acct)
        if kind is None:
            problems.append(f"Source account {acct} does not exist.")
        elif kind not in SOURCE_TYPES:
            problems.append(f"Source account {acct} is a {kind} account; closing takes temporary accounts only.")
    dest_kind = account_types.get(rule.destination)
    if dest_kind is None:
        problems.append("Pick a destination equity account.")
    elif dest_kind not in DESTINATION_TYPES:
        problems.append("The destination must be an equity account.")
    if rule.frequency not in FREQUENCIES:
        problems.append("Frequency must be monthly, quarterly or yearly.")
    if not rule.closing_date:
        problems.append("Set the closing date.")
    return problems
