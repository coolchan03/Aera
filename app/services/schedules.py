"""Prepaid and accrual schedules (M09.04): straight-line amortization over
whole months, revisions that keep what is already posted, and runs that post
one month through the journal boundary exactly once."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal, ROUND_DOWN

from sqlalchemy.orm import Session

from app.models.accounts import Account
from app.models.schedules import AmortSchedule, AmortScheduleRevision, AmortScheduleRun
from app.services.accounting import create_journal_entry

CENT = Decimal("0.01")


# ---------------------------------------------------------------------------
# Pure arithmetic
# ---------------------------------------------------------------------------


def straight_line(total: Decimal, months: int) -> list[Decimal]:
    """Spread `total` over `months` equal parts to the cent. Each part is the
    total in cents divided by the months, rounded down; the cents left over
    go to the last month, so the parts add to the total exactly."""
    if months < 1:
        raise ValueError("A schedule runs for at least one month.")
    if total < 0:
        raise ValueError("A schedule's total cannot be negative.")
    cents = int((Decimal(total) / CENT).to_integral_value(rounding=ROUND_DOWN))
    if Decimal(total) != Decimal(cents) * CENT:
        raise ValueError("A schedule total is whole cents.")
    base = cents // months
    parts = [base] * months
    parts[-1] += cents - base * months
    return [(Decimal(p) * CENT) for p in parts]


def month_start(d: date) -> date:
    return date(d.year, d.month, 1)


def add_months(d: date, n: int) -> date:
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def window(start_period: date, months: int) -> list[date]:
    start = month_start(start_period)
    return [add_months(start, i) for i in range(months)]


# ---------------------------------------------------------------------------
# Schedules and revisions
# ---------------------------------------------------------------------------


def _accounts_ok(db: Session, balance_id: int, expense_id: int) -> None:
    for acct_id, label in ((balance_id, "balance"), (expense_id, "expense")):
        if db.get(Account, acct_id) is None:
            raise LookupError(f"The {label} account does not exist")


def create_schedule(
    db: Session,
    *,
    kind: str,
    name: str,
    balance_account_id: int,
    expense_account_id: int,
    total: Decimal,
    months: int,
    start_period: date,
    actor: str,
) -> AmortSchedule:
    if kind not in ("prepaid", "accrual"):
        raise ValueError("A schedule is prepaid or accrual.")
    if not (name or "").strip():
        raise ValueError("A schedule needs a name.")
    straight_line(total, months)  # validates the terms
    _accounts_ok(db, balance_account_id, expense_account_id)
    sched = AmortSchedule(
        kind=kind,
        name=name.strip(),
        balance_account_id=balance_account_id,
        expense_account_id=expense_account_id,
        total=Decimal(total),
        months=months,
        start_period=month_start(start_period),
        revision=1,
        active=True,
    )
    db.add(sched)
    db.flush()
    _record_revision(db, sched, actor)
    return sched


def _record_revision(db: Session, sched: AmortSchedule, actor: str) -> None:
    db.add(
        AmortScheduleRevision(
            schedule_id=sched.id,
            revision=sched.revision,
            total=sched.total,
            months=sched.months,
            start_period=sched.start_period,
            recorded_by=actor.strip(),
        )
    )
    db.flush()


def posted_runs(db: Session, schedule_id: int) -> dict[date, AmortScheduleRun]:
    rows = db.query(AmortScheduleRun).filter(AmortScheduleRun.schedule_id == schedule_id).all()
    return {r.period: r for r in rows}


def plan(db: Session, sched: AmortSchedule) -> list[dict]:
    """Every month of the current terms, with its amount. A posted month keeps
    the amount it posted; the rest share what is left, spread straight-line."""
    runs = posted_runs(db, sched.id)
    periods = window(sched.start_period, sched.months)
    unposted = [p for p in periods if p not in runs]
    posted_sum = sum((Decimal(r.amount) for r in runs.values()), Decimal("0"))
    remaining = Decimal(sched.total) - posted_sum
    shares = iter(straight_line(remaining, len(unposted))) if unposted else iter(())
    out = []
    for p in periods:
        if p in runs:
            out.append({"period": p, "amount": Decimal(runs[p].amount), "posted": True})
        else:
            out.append({"period": p, "amount": next(shares), "posted": False})
    return out


def revise(
    db: Session,
    schedule_id: int,
    *,
    total: Decimal,
    months: int,
    start_period: date,
    actor: str,
) -> AmortSchedule:
    sched = db.get(AmortSchedule, schedule_id)
    if sched is None:
        raise LookupError("Schedule not found")
    straight_line(total, months)
    runs = posted_runs(db, sched.id)
    new_window = set(window(start_period, months))
    if any(p not in new_window for p in runs):
        raise ValueError("A revision cannot drop a month that is already posted.")
    posted_sum = sum((Decimal(r.amount) for r in runs.values()), Decimal("0"))
    if Decimal(total) < posted_sum:
        raise ValueError("A revision cannot take back more than is already posted.")
    unposted = [p for p in new_window if p not in runs]
    if not unposted and Decimal(total) != posted_sum:
        raise ValueError("Every month is posted, so the total must equal what was posted.")
    sched.total = Decimal(total)
    sched.months = months
    sched.start_period = month_start(start_period)
    sched.revision = sched.revision + 1
    db.flush()
    _record_revision(db, sched, actor)
    return sched


# ---------------------------------------------------------------------------
# Runs: one month posted through the journal, at most once
# ---------------------------------------------------------------------------


def run_period(db: Session, schedule_id: int, period: date, *, actor: str) -> bool:
    """Post the month's amount. Returns False, and posts nothing, when that
    month has already run."""
    sched = db.get(AmortSchedule, schedule_id)
    if sched is None:
        raise LookupError("Schedule not found")
    target = month_start(period)
    existing = posted_runs(db, sched.id)
    if target in existing:
        return False
    row = next((r for r in plan(db, sched) if r["period"] == target), None)
    if row is None:
        raise ValueError("That month is outside the schedule.")
    amount = Decimal(row["amount"])
    if amount <= 0:
        raise ValueError("Nothing is left to post for that month.")
    lines = [
        {"account_id": sched.expense_account_id, "debit": amount, "credit": Decimal("0")},
        {"account_id": sched.balance_account_id, "debit": Decimal("0"), "credit": amount},
    ]
    txn = create_journal_entry(
        db,
        month_end(target),
        f"{sched.name} {target.strftime('%Y-%m')}",
        lines,
        source_type="amort_schedule_run",
        posted_by=actor,
    )
    db.flush()
    db.add(
        AmortScheduleRun(
            schedule_id=sched.id,
            period=target,
            revision=sched.revision,
            amount=amount,
            transaction_id=txn.id,
        )
    )
    db.flush()
    return True


def run_through(db: Session, schedule_id: int, through: date, *, actor: str) -> list[date]:
    """Post every month up to and including `through` that has not run yet,
    in order. Returns the months it posted."""
    sched = db.get(AmortSchedule, schedule_id)
    if sched is None:
        raise LookupError("Schedule not found")
    last = month_start(through)
    posted = []
    for row in plan(db, sched):
        if row["period"] > last or row["posted"]:
            continue
        if run_period(db, schedule_id, row["period"], actor=actor):
            posted.append(row["period"])
    return posted


def posted_total(db: Session, schedule_id: int) -> Decimal:
    return sum((Decimal(r.amount) for r in posted_runs(db, schedule_id).values()), Decimal("0"))
