"""DRAFT (M13.01 - M13.04): loan schedules.

Two kinds:
- "compound": amortizing. Level payment for the current rate over the remaining
  periods; each period's interest = round(opening x monthly rate); the final
  payment is opening + interest so the balance ends at exactly zero.
- "simple": interest only on the original principal each period, principal
  returned at the end (balloon).

rate_changes: [(period_number, annual_rate)] with period_number >= 1. The rate
in force for a period is the latest change at or before it (fixed = one change).
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def _q(v: Decimal) -> Decimal:
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def level_payment(balance: Decimal, monthly_rate: Decimal, periods: int) -> Decimal:
    if monthly_rate == 0:
        return _q(balance / periods)
    factor = monthly_rate / (1 - (1 + monthly_rate) ** (-periods))
    return _q(balance * factor)


def rate_for(rate_changes: list[tuple[int, Decimal]], period: int) -> Decimal:
    rate = None
    for start, annual in sorted(rate_changes):
        if start <= period:
            rate = Decimal(annual)
    if rate is None:
        raise ValueError("No rate applies from period 1")
    return rate


def schedule(principal: Decimal, n: int, rate_changes: list[tuple[int, Decimal]], kind: str = "compound") -> list[dict]:
    if kind not in ("compound", "simple"):
        raise ValueError("kind must be compound or simple")
    if n < 1 or Decimal(principal) <= 0:
        raise ValueError("A loan needs a positive principal and at least one period")
    rows = []
    balance = Decimal(principal)
    payment = None
    last_rate = None
    for k in range(1, n + 1):
        annual = rate_for(rate_changes, k)
        monthly = annual / 12
        if kind == "simple":
            interest = _q(Decimal(principal) * monthly)
            principal_paid = Decimal("0")
            if k == n:
                principal_paid = Decimal(principal)
            pay = interest + principal_paid
            closing = Decimal(principal) - principal_paid
        else:
            if payment is None or annual != last_rate:
                payment = level_payment(balance, monthly, n - k + 1)
                last_rate = annual
            interest = _q(balance * monthly)
            if k == n:
                pay = balance + interest  # final adjustment: clears the balance exactly
            else:
                pay = payment
            principal_paid = pay - interest
            closing = balance - principal_paid
        rows.append({
            "period": k, "annual_rate": annual, "opening": balance,
            "interest": interest, "principal": principal_paid,
            "payment": pay, "closing": closing,
        })
        balance = closing
    return rows


def schedule_full(
    principal: Decimal,
    n: int,
    rate_changes: list[tuple[int, Decimal]],
    kind: str = "compound",
    fees: dict | None = None,
    escrow: Decimal = Decimal("0"),
    extra: dict | None = None,
) -> list[dict]:
    """Schedule with fees, a monthly escrow and extra principal (M13.02).

    fees: {period: amount}, paid in cash that period, never applied to principal.
    escrow: amount paid into escrow every period, never applied to principal or interest.
    extra: {period: amount}, extra principal applied that period. The level payment
    is recast over the remaining periods after each extra payment, so later interest
    falls. A regular payment is still due each period.
    """
    fees = fees or {}
    extra = extra or {}
    if kind not in ("compound", "simple"):
        raise ValueError("kind must be compound or simple")
    balance = Decimal(principal)
    payment = None
    last_rate = None
    rows = []
    for k in range(1, n + 1):
        annual = rate_for(rate_changes, k)
        monthly = annual / 12
        if kind == "simple":
            interest = _q(Decimal(principal) * monthly)
            regular = Decimal(principal) if k == n else Decimal("0")
        else:
            if payment is None or annual != last_rate:
                payment = level_payment(balance, monthly, n - k + 1)
                last_rate = annual
            interest = _q(balance * monthly)
            if k == n:
                regular = balance
            else:
                regular = payment - interest
        regular = min(regular, balance)
        pre = extra.get(k, Decimal("0"))
        pre = min(Decimal(pre), balance - regular)
        closing = balance - regular - pre
        rows.append({
            "period": k, "annual_rate": annual, "opening": balance,
            "interest": interest, "principal": regular + pre, "extra": pre,
            "fee": Decimal(fees.get(k, 0)), "escrow": Decimal(escrow),
            "cash_total": interest + regular + pre + Decimal(fees.get(k, 0)) + Decimal(escrow),
            "closing": closing,
        })
        balance = closing
        if pre > 0 and kind == "compound" and balance > 0 and k < n:
            payment = level_payment(balance, monthly, n - k)  # recast after an extra payment
            last_rate = annual
    return rows
