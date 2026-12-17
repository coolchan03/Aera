"""Accountant controls: reclassification as approved reversal plus replacement. Pure planning logic;
the resulting entries still go through the common posting boundary."""
from dataclasses import dataclass
from decimal import Decimal


class ControlError(ValueError):
    pass


@dataclass(frozen=True)
class Line:
    account: str
    amount: Decimal


@dataclass(frozen=True)
class Entry:
    entry_id: str
    date: str  # ISO YYYY-MM-DD
    lines: tuple


@dataclass(frozen=True)
class ReclassificationPlan:
    original_entry_id: str
    reversal: Entry
    replacement: Entry


def plan_reclassification(entry, from_account, to_account, reversal_date, approved, closed_through):
    if not approved:
        raise ControlError("reclassification requires explicit approval")
    if closed_through is not None and reversal_date <= closed_through:
        raise ControlError(f"{reversal_date} is in a locked period (closed through {closed_through})")
    if not any(l.account == from_account for l in entry.lines):
        raise ControlError(f"entry {entry.entry_id!r} has no line on {from_account!r}")
    reversal = Entry(f"{entry.entry_id}-REV", reversal_date,
                     tuple(Line(l.account, -l.amount) for l in entry.lines))
    replacement = Entry(f"{entry.entry_id}-REPL", reversal_date,
                        tuple(Line(to_account if l.account == from_account else l.account, l.amount)
                              for l in entry.lines))
    return ReclassificationPlan(entry.entry_id, reversal, replacement)


class ClosingChecklist:
    """Immutable closing checklist; a period can close only when every item is complete."""

    def __init__(self, period, items, completed=None):
        items = list(items)
        if len(set(items)) != len(items):
            raise ControlError("duplicate checklist item names")
        self.period = period
        self.items = tuple(items)
        self.completed = dict(completed or {})

    def open_items(self):
        return [i for i in self.items if i not in self.completed]

    def can_close(self):
        return not self.open_items()

    def complete(self, item, by):
        if item not in self.items:
            raise ControlError(f"unknown checklist item {item!r}")
        if not by or not by.strip():
            raise ControlError("completion requires a named actor")
        return ClosingChecklist(self.period, self.items, {**self.completed, item: by})
