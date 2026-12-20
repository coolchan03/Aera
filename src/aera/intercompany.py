"""Intercompany reciprocal matching. Detects differences; never alters any entity's entries.

Every entry carries its declared currency and an optional source record id. Mixed currencies
inside one reciprocal link are rejected. Matched results keep entry provenance (entity,
counterparty, source id, amount and date). Consolidation can take reciprocal entries, report or
refuse unmatched balances before applying eliminations, and retains approval and reversal
metadata for every elimination.
"""
from dataclasses import dataclass, field
from decimal import Decimal
import re


class IntercompanyError(ValueError):
    pass


def _currency(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z]{3}", value):
        raise IntercompanyError("currency must be a three-letter uppercase code")
    return value


@dataclass(frozen=True)
class IcEntry:
    entity: str
    counterparty: str
    link_id: str
    amount: Decimal  # receivable positive, payable negative
    date: str
    currency: str = "USD"
    source_id: str = ""

    def __post_init__(self):
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise IntercompanyError("amount must be a finite Decimal")
        for label, value in (("entity", self.entity), ("counterparty", self.counterparty),
                             ("link id", self.link_id), ("date", self.date)):
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise IntercompanyError(f"{label} is required and must be at most 128 characters")
        _currency(self.currency)
        if not isinstance(self.source_id, str) or len(self.source_id) > 128:
            raise IntercompanyError("source id must be text of at most 128 characters")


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
    provenance: tuple = ()


def match_intercompany(entries):
    by_link = {}
    for entry in entries:
        if not isinstance(entry, IcEntry):
            raise IntercompanyError("intercompany entries must be IcEntry values")
        by_link.setdefault(entry.link_id, []).append(entry)
    matched, issues, provenance = [], [], []
    for link_id, group in by_link.items():
        if len(group) > 2:
            raise IntercompanyError(f"link {link_id!r} has {len(group)} entries; expected at most 2")
        currencies = {entry.currency for entry in group}
        if len(currencies) > 1:
            raise IntercompanyError(
                f"link {link_id!r} mixes currencies: {', '.join(sorted(currencies))}")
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
        provenance.append({
            "link_id": link_id, "currency": a.currency,
            "entries": tuple(
                {"entity": item.entity, "counterparty": item.counterparty,
                 "source_id": item.source_id, "amount": str(item.amount), "date": item.date}
                for item in (a, b)),
        })
        if a.date != b.date:
            issues.append(IcIssue("timing_difference", link_id, Decimal("0"), f"{a.date} vs {b.date}"))
    return IcResult(tuple(matched), issues, tuple(provenance))


@dataclass(frozen=True)
class Elimination:
    elimination_id: str
    adjustments: dict   # account -> amount (debit positive); must sum to zero
    approved_by: str
    description: str
    currency: str = "USD"
    source_ids: tuple = ()
    approved_on: str = ""
    reverses: str = ""
    reversed_by: str = ""

    def __post_init__(self):
        _currency(self.currency)
        if not isinstance(self.source_ids, (tuple, list)):
            raise IntercompanyError("source ids must be a tuple of record ids")
        for item in self.source_ids:
            if not isinstance(item, str) or not item.strip() or len(item) > 128:
                raise IntercompanyError("source ids must be nonempty text values")
        if not isinstance(self.approved_on, str) or len(self.approved_on) > 32:
            raise IntercompanyError("approved date must be text of at most 32 characters")
        for label, value in (("reverses", self.reverses), ("reversed by", self.reversed_by)):
            if not isinstance(value, str) or len(value) > 128:
                raise IntercompanyError(f"{label} must be text of at most 128 characters")
        object.__setattr__(self, "source_ids", tuple(self.source_ids))


@dataclass(frozen=True)
class Consolidated:
    balances: dict
    eliminations: tuple
    issues: tuple = ()
    provenance: dict = field(default_factory=dict)


def consolidate(entity_balances, eliminations, *, entity_currencies=None, ic_entries=None,
                currency="USD"):
    """Sum entity trial balances and apply approved, balanced eliminations. Inputs are never modified.

    When entity_currencies is given, every entity must use the declared policy currency; mixed
    currencies are refused. When ic_entries is given, reciprocal balances are matched first:
    unmatched, amount-mismatch and wrong-counterparty links refuse consolidation instead of being
    silently summed. Timing differences are returned in issues. Eliminations keep approval and
    reversal history; reversal links must exist in both directions.
    """
    policy_currency = _currency(currency)
    if entity_currencies is not None:
        if not isinstance(entity_currencies, dict):
            raise IntercompanyError("entity currencies must be a mapping")
        for entity in entity_balances:
            entity_currency = entity_currencies.get(entity)
            if entity_currency is None:
                raise IntercompanyError(f"entity {entity!r} has no declared currency")
            _currency(entity_currency)
            if entity_currency != policy_currency:
                raise IntercompanyError(
                    f"entity {entity!r} uses {entity_currency} but the consolidation policy is "
                    f"{policy_currency}; mixed currencies are refused")
        extra = set(entity_currencies) - set(entity_balances)
        if extra:
            raise IntercompanyError(f"currency declared for unknown entity {sorted(extra)[0]!r}")
    balances = {}
    for entity, accounts in entity_balances.items():
        if sum(accounts.values(), Decimal("0")) != 0:
            raise IntercompanyError(f"entity {entity!r} trial balance does not sum to zero")
        for account, amount in accounts.items():
            balances[account] = balances.get(account, Decimal("0")) + amount

    ic_issues = []
    intercompany_provenance = ()
    if ic_entries is not None:
        entries = tuple(ic_entries)
        for entry in entries:
            if not isinstance(entry, IcEntry):
                raise IntercompanyError("intercompany entries must be IcEntry values")
            if entry.currency != policy_currency:
                raise IntercompanyError(
                    f"entry {entry.link_id!r} uses {entry.currency} but the consolidation policy is "
                    f"{policy_currency}; mixed currencies are refused")
        matched = match_intercompany(entries)
        blocking = [issue for issue in matched.issues
                    if issue.kind in ("unmatched", "amount_mismatch", "entity_mismatch")]
        if blocking:
            details = "; ".join(f"{issue.kind} {issue.link_id}: {issue.detail}" for issue in blocking)
            raise IntercompanyError(f"intercompany balances do not tie: {details}")
        ic_issues = list(matched.issues)
        intercompany_provenance = matched.provenance

    by_id = {}
    for elimination in eliminations:
        if not isinstance(elimination, Elimination):
            raise IntercompanyError("eliminations must be Elimination values")
        if elimination.elimination_id in by_id:
            raise IntercompanyError(f"duplicate elimination id {elimination.elimination_id!r}")
        by_id[elimination.elimination_id] = elimination
    for elimination in eliminations:
        if not elimination.approved_by or not elimination.approved_by.strip():
            raise IntercompanyError(f"elimination {elimination.elimination_id!r} is not approved")
        if elimination.currency != policy_currency:
            raise IntercompanyError(
                f"elimination {elimination.elimination_id!r} uses {elimination.currency} but the "
                f"consolidation policy is {policy_currency}")
        if sum(elimination.adjustments.values(), Decimal("0")) != 0:
            raise IntercompanyError(f"elimination {elimination.elimination_id!r} does not balance")
        if elimination.reverses:
            original = by_id.get(elimination.reverses)
            if original is None:
                raise IntercompanyError(
                    f"elimination {elimination.elimination_id!r} reverses unknown "
                    f"{elimination.reverses!r}")
            if original.reversed_by != elimination.elimination_id:
                raise IntercompanyError(
                    f"elimination {elimination.reverses!r} does not record "
                    f"{elimination.elimination_id!r} as its replacement")
        if elimination.reversed_by:
            replacement = by_id.get(elimination.reversed_by)
            if replacement is None:
                raise IntercompanyError(
                    f"elimination {elimination.elimination_id!r} names an unknown replacement "
                    f"{elimination.reversed_by!r}")
            if replacement.reverses != elimination.elimination_id:
                raise IntercompanyError(
                    f"replacement {elimination.reversed_by!r} does not record that it reverses "
                    f"{elimination.elimination_id!r}")
    for elimination in eliminations:
        for account, amount in elimination.adjustments.items():
            balances[account] = balances.get(account, Decimal("0")) + amount

    provenance = {
        "policy_currency": policy_currency,
        "entity_currencies": dict(entity_currencies) if entity_currencies is not None else {},
        "matched_entries": intercompany_provenance,
        "elimination_ids": tuple(e.elimination_id for e in eliminations),
        "source_ids": tuple(item for e in eliminations for item in e.source_ids),
        "reversed_eliminations": tuple(e.elimination_id for e in eliminations if e.reversed_by),
        "replacement_eliminations": tuple(e.elimination_id for e in eliminations if e.reverses),
    }
    return Consolidated(balances, tuple(eliminations), tuple(ic_issues), provenance)
