"""Collections workflow as data: states, allowed transitions and reminder rows.

Reminder thresholds are caller-supplied. Nothing here sends mail or posts to a book.
"""
from datetime import date
from decimal import Decimal


class CollectionError(ValueError):
    pass


_TRANSITIONS = {
    "current": frozenset({"reminded", "escalated", "paid"}),
    "reminded": frozenset({"reminded", "escalated", "paid"}),
    "escalated": frozenset({"written_off", "paid"}),
    "written_off": frozenset(),
    "paid": frozenset(),
}


def advance(state, target):
    if state not in _TRANSITIONS:
        raise CollectionError(f"unknown collection state {state!r}")
    if target not in _TRANSITIONS:
        raise CollectionError(f"unknown collection state {target!r}")
    if target not in _TRANSITIONS[state]:
        raise CollectionError(f"cannot move collection state from {state!r} to {target!r}")
    return target


def reminders_due(invoice, as_of, schedule_days):
    if not schedule_days or any(type(d) is not int or d <= 0 for d in schedule_days):
        raise CollectionError("schedule_days must be positive integers")
    if list(schedule_days) != sorted(set(schedule_days)):
        raise CollectionError("schedule_days must be strictly ascending")
    if type(invoice["balance"]) is not Decimal:
        raise CollectionError("balance must be Decimal")
    if invoice["balance"] <= 0:
        return []
    days = (date.fromisoformat(as_of) - date.fromisoformat(invoice["due_on"])).days
    return [{"step": step, "invoice_id": invoice["id"], "days_past_due": days,
             "threshold_days": threshold, "balance": invoice["balance"]}
            for step, threshold in enumerate(schedule_days, start=1)
            if days >= threshold]


def collections_summary(invoices, as_of, schedule_days, states):
    """UI-neutral rows: one plain dict per invoice with its state and due reminders.

    states maps invoice id to a recorded state; unknown invoices start as current.
    A paid balance is reported as paid. Nothing is sent or posted here.
    """
    rows = []
    for invoice in invoices:
        reminders = reminders_due(invoice, as_of, schedule_days)
        if invoice["balance"] == 0:
            state = "paid"
        else:
            state = states.get(invoice["id"], "current")
            if state == "current" and reminders:
                state = "reminded"
        rows.append({"invoice_id": invoice["id"], "state": state,
                     "balance": invoice["balance"], "reminders": reminders})
    return rows
