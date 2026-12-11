# ============================================================================
# Financial goals and their progress (M12.06).
#
# Each goal has an entity, a period, a baseline and a target. Progress is
# computed from the ledger on the accrual basis and names the report it came
# from. Formulas (stated here because the spec gives the fields, not formulas):
#
#   profit      actual = net income for the period (P&L).
#               progress % = (actual - baseline) / (target - baseline) x 100.
#               met when actual >= target.
#   min_balance actual = lowest bank balance at any month-end in the period.
#               progress % = (actual - baseline) / (target - baseline) x 100.
#               met when actual >= target.
#   roi         baseline is the investment (must be > 0). actual % =
#               (net income - investment) / investment x 100. target is a
#               percentage. progress % = actual % / target % x 100.
#               met when actual % >= target %.
#
# Forecast comparison is not part of this version; progress is against actuals.
# ============================================================================

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.accounts import Account
from app.models.goals import FinancialGoal
from app.models.transactions import Transaction, TransactionLine

GOAL_TYPES = ("profit", "min_balance", "roi")
CENT = Decimal("0.01")


def _cents(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def validate(goal_type, entity, start, end, baseline, target) -> None:
    if goal_type not in GOAL_TYPES:
        raise ValueError(f"goal_type must be one of {', '.join(GOAL_TYPES)}")
    if not entity or not str(entity).strip():
        raise ValueError("entity is required")
    if start > end:
        raise ValueError("period start is after period end")
    if goal_type == "roi" and Decimal(str(baseline)) <= 0:
        raise ValueError("an ROI goal needs an investment baseline above zero")


def bank_balance_at(db: Session, day: date) -> Decimal:
    bank_ids = [a.id for a in db.query(Account).filter(Account.bank_kind == "bank").all()]
    if not bank_ids:
        return Decimal("0.00")
    total = (
        db.query(func.coalesce(func.sum(TransactionLine.debit - TransactionLine.credit), 0))
        .join(Transaction, TransactionLine.transaction_id == Transaction.id)
        .filter(TransactionLine.account_id.in_(bank_ids), Transaction.date <= day)
        .scalar()
    )
    return _cents(total)


def month_ends(start: date, end: date) -> list[date]:
    out = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        last = date(y, m, calendar.monthrange(y, m)[1])
        if start <= last <= end:
            out.append(last)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def net_income(db: Session, start: date, end: date) -> Decimal:
    from app.routes.reports.financial import profit_loss

    pl = profit_loss(start, end, db, basis="accrual")
    return _cents(Decimal(str(pl["net_operating_income"])) + Decimal(str(pl["net_other_income"])))


def progress(db: Session, goal: FinancialGoal) -> dict:
    start, end = goal.period_start, goal.period_end
    baseline = _cents(goal.baseline)
    target = _cents(goal.target)
    source = {"report": None, "start_date": start.isoformat(), "end_date": end.isoformat(), "basis": "accrual"}

    if goal.goal_type == "profit":
        actual = net_income(db, start, end)
        source["report"] = "profit-loss"
        pct = None if target == baseline else (actual - baseline) / (target - baseline) * 100
        met = actual >= target
    elif goal.goal_type == "min_balance":
        balances = {d.isoformat(): bank_balance_at(db, d) for d in month_ends(start, end)}
        actual = min(balances.values()) if balances else Decimal("0.00")
        source.update({"report": "bank-balances", "month_end_balances": {k: str(v) for k, v in balances.items()}})
        pct = None if target == baseline else (actual - baseline) / (target - baseline) * 100
        met = actual >= target
    else:
        investment = baseline
        ni = net_income(db, start, end)
        actual = ((ni - investment) / investment * 100).quantize(CENT, rounding=ROUND_HALF_UP)
        source["report"] = "profit-loss"
        pct = None if target == 0 else actual / target * 100
        met = actual >= target
        return _result(goal, source, actual, target, pct, met, extra={"net_income": str(ni), "investment": str(investment)})
    return _result(goal, source, actual, target, pct, met)


def _result(goal, source, actual, target, pct, met, extra=None) -> dict:
    out = {
        "id": goal.id,
        "name": goal.name,
        "goal_type": goal.goal_type,
        "entity": goal.entity,
        "period_start": goal.period_start.isoformat(),
        "period_end": goal.period_end.isoformat(),
        "baseline": str(_cents(goal.baseline)),
        "target": str(target),
        "actual": str(_cents(actual)) if goal.goal_type != "roi" else str(actual),
        "progress_percent": None if pct is None else str(Decimal(str(pct)).quantize(CENT, rounding=ROUND_HALF_UP)),
        "met": bool(met),
        "source": source,
    }
    if extra:
        out.update(extra)
    return out
