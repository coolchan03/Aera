"""Import split plan records for loan payments: manual, suggested or automatic.

Principal reduces the balance and is never expensed by default (expense_principal = 0).
Suggested and automatic plans always need human approval before any posting.
"""
from dataclasses import dataclass
from decimal import Decimal

MODES = ("manual", "suggested", "automatic")


class SplitPlanError(ValueError):
    pass


@dataclass(frozen=True)
class SplitRecord:
    period: int
    mode: str
    interest: Decimal
    principal: Decimal
    fees: Decimal
    escrow: Decimal
    expense_principal: Decimal
    needs_approval: bool


def plan_import_split(rows, period, fees, escrow, mode, manual=None):
    if mode not in MODES:
        raise SplitPlanError(f"unknown mode {mode!r}")
    if not 1 <= period <= len(rows):
        raise SplitPlanError(f"period {period} not in schedule")
    for name, value in (("fees", fees), ("escrow", escrow)):
        if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
            raise SplitPlanError(f"{name} must be a non-negative finite Decimal")
    row = rows[period - 1]
    def field(name):
        value = row[name] if isinstance(row, dict) else getattr(row, name)
        if isinstance(value, str):
            try:
                return Decimal(value)
            except Exception:
                raise SplitPlanError(f"row {name} is not a number") from None
        return value
    expected = field("payment") + fees + escrow
    if mode == "manual":
        if manual is None or len(manual) != 4:
            raise SplitPlanError("manual mode needs (interest, principal, fees, escrow)")
        interest, principal, f, e = manual
        for name, value in (("interest", interest), ("principal", principal), ("fees", f), ("escrow", e)):
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise SplitPlanError(f"manual {name} must be a non-negative finite Decimal")
        if interest + principal + f + e != expected:
            raise SplitPlanError(f"manual split must total {expected}")
        return SplitRecord(period, mode, interest, principal, f, e, Decimal("0"), needs_approval=False)
    return SplitRecord(period, mode, field("interest"), field("principal"), fees, escrow, Decimal("0"),
                       needs_approval=True)
