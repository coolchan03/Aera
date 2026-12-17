"""Intercompany reciprocal matching. Detects differences; never alters any entity's entries."""
from dataclasses import dataclass
from decimal import Decimal


class IntercompanyError(ValueError):
    pass


@dataclass(frozen=True)
class IcEntry:
    entity: str
    counterparty: str
    link_id: str
    amount: Decimal  # receivable positive, payable negative
    date: str

    def __post_init__(self):
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise IntercompanyError("amount must be a finite Decimal")


@dataclass(frozen=True)
class IcIssue:
    kind: str  # unmatched, amount_mismatch, timing_difference, entity_mismatch
    link_id: str
    difference: Decimal
    detail: str


@dataclass(frozen=True)
class IcResult:
    matched: tuple
    issues: list


def match_intercompany(entries):
    by_link = {}
    for entry in entries:
        by_link.setdefault(entry.link_id, []).append(entry)
    matched, issues = [], []
    for link_id, group in by_link.items():
        if len(group) > 2:
            raise IntercompanyError(f"link {link_id!r} has {len(group)} entries; expected at most 2")
        if len(group) == 1:
            issues.append(IcIssue("unmatched", link_id, group[0].amount, f"only {group[0].entity} recorded it"))
            continue
        a, b = group
        if not (a.entity == b.counterparty and b.entity == a.counterparty):
            issues.append(IcIssue("entity_mismatch", link_id, Decimal("0"), "entries do not reference each other"))
            continue
        difference = a.amount + b.amount
        if difference != 0:
            issues.append(IcIssue("amount_mismatch", link_id, abs(difference), "reciprocal amounts differ"))
            continue
        matched.append(link_id)
        if a.date != b.date:
            issues.append(IcIssue("timing_difference", link_id, Decimal("0"), f"{a.date} vs {b.date}"))
    return IcResult(tuple(matched), issues)


@dataclass(frozen=True)
class Elimination:
    elimination_id: str
    adjustments: dict   # account -> amount (debit positive); must sum to zero
    approved_by: str
    description: str


@dataclass(frozen=True)
class Consolidated:
    balances: dict
    eliminations: tuple


def consolidate(entity_balances, eliminations):
    """Sum entity trial balances and apply approved, balanced eliminations. Inputs are never modified."""
    balances = {}
    for entity, accounts in entity_balances.items():
        if sum(accounts.values(), Decimal("0")) != 0:
            raise IntercompanyError(f"entity {entity!r} trial balance does not sum to zero")
        for account, amount in accounts.items():
            balances[account] = balances.get(account, Decimal("0")) + amount
    for elimination in eliminations:
        if not elimination.approved_by or not elimination.approved_by.strip():
            raise IntercompanyError(f"elimination {elimination.elimination_id!r} is not approved")
        if sum(elimination.adjustments.values(), Decimal("0")) != 0:
            raise IntercompanyError(f"elimination {elimination.elimination_id!r} does not balance")
        for account, amount in elimination.adjustments.items():
            balances[account] = balances.get(account, Decimal("0")) + amount
    return Consolidated(balances, tuple(eliminations))
