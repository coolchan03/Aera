"""Accountant controls: reclassification as approved reversal plus replacement. Pure planning logic;
the resulting entries still go through the common posting boundary."""
from dataclasses import dataclass, replace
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


def check_postable(posted_on, closed_through):
    """Lock rule shared by every posting or mutation: dates on or before the lock are rejected."""
    from datetime import date
    try:
        posted = date.fromisoformat(posted_on)
    except (TypeError, ValueError):
        raise ControlError(f"invalid posting date {posted_on!r}") from None
    if closed_through is None:
        return
    if posted <= date.fromisoformat(closed_through):
        raise ControlError(f"{posted_on} is in a locked period (closed through {closed_through})")


@dataclass(frozen=True)
class AdjustingProposal:
    """Nonposting adjusting-entry proposal. Native posting stays pending native."""
    proposal_id: str
    lines: tuple
    reason: str
    proposed_by: str
    status: str = "proposed"
    approved_by: str = ""
    native_status: str = "pending native"

    posts_to_ledger = False


@dataclass(frozen=True)
class ReversalRecord:
    reversal_of: str
    lines: tuple
    reversal_date: str
    native_status: str = "pending native"
    status: str = "planned"

    posts_to_ledger = False


def propose_adjusting_entry(proposal_id, lines, reason, proposed_by):
    if not isinstance(reason, str) or not reason.strip():
        raise ControlError("an adjusting entry needs a reason")
    if not isinstance(proposed_by, str) or not proposed_by.strip():
        raise ControlError("an adjusting entry needs a proposer")
    if not lines:
        raise ControlError("an adjusting entry needs lines")
    for line in lines:
        if type(line.amount) is not Decimal or not line.amount.is_finite():
            raise ControlError("adjusting amounts must be finite Decimal values")
    if sum((l.amount for l in lines), Decimal("0")) != 0:
        raise ControlError("adjusting entry does not balance")
    return AdjustingProposal(proposal_id, tuple(lines), reason, proposed_by)


def approve_adjusting_entry(proposal, approver):
    if proposal.status != "proposed":
        raise ControlError(f"only a proposed entry can be approved, not {proposal.status!r}")
    if not isinstance(approver, str) or not approver.strip():
        raise ControlError("an approver is required")
    if approver == proposal.proposed_by:
        raise ControlError("the proposer cannot approve their own adjusting entry")
    return replace(proposal, status="approved", approved_by=approver)


def plan_reversal_record(approved, reversal_date, closed_through):
    if not isinstance(approved, AdjustingProposal) or approved.status != "approved":
        raise ControlError("reversals can only be planned against an approved entry")
    check_postable(reversal_date, closed_through)
    lines = tuple(Line(l.account, -l.amount) for l in approved.lines)
    return ReversalRecord(reversal_of=approved.proposal_id, lines=lines, reversal_date=reversal_date)
