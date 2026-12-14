"""Repairs and maintenance review prompt.

When repairs are a large part of a period's expenses, some of them may be
improvements that need to be capitalized and depreciated instead of expensed.
This check only raises that question for review. It never reclassifies,
posts or changes anything.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

from .ledger import LedgerView, money, parse_money

REPAIRS_ROLE = "repairs_maintenance"
# Expense accounts left out of the operating expense total.
EXCLUDED_ROLES = ("federal_income_tax", "depreciation_expense", "amortization_expense")
DEFAULT_SHARE_THRESHOLD = Fraction(10, 100)
DEFAULT_ITEM_THRESHOLD = Fraction(2500)


def _percent(value):
    if value is None:
        return None
    exact = Decimal(value.numerator) / Decimal(value.denominator) * 100
    return str(exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class RepairItem:
    transaction_id: str
    split_id: str
    account_id: str
    account: str
    posted_on: date
    description: str
    amount: Fraction

    def as_dict(self):
        return {"transaction_id": self.transaction_id, "split_id": self.split_id,
                "account_id": self.account_id, "account": self.account,
                "posted_on": self.posted_on.isoformat(), "description": self.description,
                "amount": money(self.amount)}


@dataclass(frozen=True)
class RepairsCheck:
    start: date
    end: date
    repairs_total: Fraction
    expenses_total: Fraction
    share: Fraction | None
    share_threshold: Fraction
    item_threshold: Fraction
    warning: str | None = None
    items: tuple = ()
    repairs_account_ids: tuple = ()
    excluded_account_ids: tuple = ()
    messages: tuple = field(default_factory=tuple)

    @property
    def needs_review(self):
        return self.warning is not None or bool(self.items)

    def as_dict(self):
        return {"period": {"start": self.start.isoformat(), "end": self.end.isoformat()},
                "repairs_total": money(self.repairs_total),
                "expenses_total": money(self.expenses_total),
                "share_percent": _percent(self.share),
                "share_threshold_percent": _percent(self.share_threshold),
                "item_threshold": money(self.item_threshold),
                "warning": self.warning, "needs_review": self.needs_review,
                "items": [item.as_dict() for item in self.items],
                "repairs_account_ids": list(self.repairs_account_ids),
                "excluded_account_ids": list(self.excluded_account_ids),
                "messages": list(self.messages)}


def _share_threshold(value):
    if isinstance(value, (bool, float)) or not isinstance(value, (Fraction, int, Decimal, str)):
        raise ValueError("Share threshold must be an exact fraction such as Fraction(10, 100).")
    value = Fraction(Decimal(value)) if isinstance(value, str) else Fraction(value)
    if not 0 < value <= 1:
        raise ValueError("Share threshold must be above 0 and at most 1.")
    return value


def repairs_check(ledger: LedgerView, start: date, end: date, *,
                  share_threshold=DEFAULT_SHARE_THRESHOLD, item_threshold=DEFAULT_ITEM_THRESHOLD):
    """Compare repairs and maintenance with operating expenses for an inclusive range.

    Operating expenses are every EXPENSE account's activity in the range,
    except accounts with the federal income tax, depreciation or amortization
    roles. Cost of goods sold and interest are included. Individual repair
    debits at or above ``item_threshold`` are listed for review.
    """
    if type(start) is not date or type(end) is not date or end < start:
        raise ValueError("Use a valid inclusive date range.")
    share_threshold = _share_threshold(share_threshold)
    item_threshold = parse_money(item_threshold)
    if item_threshold <= 0 or (item_threshold * 100).denominator != 1:
        raise ValueError("Item threshold must be a positive whole-cent amount.")
    repairs_ids = ledger.role_ids(REPAIRS_ROLE)
    excluded = set().union(*(ledger.role_ids(role) for role in EXCLUDED_ROLES)) - repairs_ids
    repairs_total = expenses_total = Fraction(0)
    items = []
    for account in sorted(ledger.accounts.values(), key=lambda a: (a.code, a.name)):
        if account.account_type != "EXPENSE" or account.account_id in excluded:
            continue
        pairs = ledger.splits(account.account_id, start, end)
        amount = sum((s.value for _, s in pairs), Fraction(0))
        expenses_total += amount
        if account.account_id in repairs_ids:
            repairs_total += amount
            label = ledger.path(account.account_id)
            items.extend(RepairItem(t.transaction_id, s.split_id, account.account_id, label,
                                    t.posted_on, t.description, s.value)
                         for t, s in pairs if s.value >= item_threshold)
    items.sort(key=lambda i: (i.posted_on, -i.amount, i.split_id))
    share = repairs_total / expenses_total if expenses_total > 0 else None
    warning, messages = None, []
    if not repairs_ids:
        messages.append("No account has the repairs and maintenance role, so nothing was checked.")
    elif share is None:
        messages.append("There are no operating expenses in this period, so no share was worked out.")
    elif share >= share_threshold:
        warning = (f"Repairs and maintenance are {_percent(share)}% of operating expenses "
                   f"({money(repairs_total)} of {money(expenses_total)}), at or above the "
                   f"{_percent(share_threshold)}% review level. Larger repairs may need to be "
                   f"capitalized and depreciated instead of expensed. Review them; nothing has "
                   f"been reclassified.")
    if items:
        messages.append(f"{len(items)} repair item(s) of {money(item_threshold)} or more may need to be "
                        f"capitalized and depreciated instead of expensed. Review each one.")
    return RepairsCheck(start, end, repairs_total, expenses_total, share, share_threshold,
                        item_threshold, warning, tuple(items), tuple(sorted(repairs_ids)),
                        tuple(sorted(excluded)), tuple(messages))
