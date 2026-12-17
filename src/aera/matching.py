"""Competing-match detection for payments against open invoices or bills. Pure logic."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class MatchResult:
    status: str  # "none", "unique" or "competing"
    candidates: tuple


def find_matches(amount, posted_on, open_items, kind, window_days=7):
    if type(amount) is not Decimal:
        raise TypeError("Amount must be Decimal")
    if window_days < 0:
        raise ValueError("window_days must be non-negative")
    anchor = date.fromisoformat(posted_on)
    hits = []
    for item in open_items:
        if item["kind"] != kind or item["amount"] != amount:
            continue
        if abs((date.fromisoformat(item["date"]) - anchor).days) <= window_days:
            hits.append(item)
    hits.sort(key=lambda item: item["id"])
    if not hits:
        status = "none"
    elif len(hits) == 1:
        status = "unique"
    else:
        status = "competing"
    return MatchResult(status=status, candidates=tuple(hits))
