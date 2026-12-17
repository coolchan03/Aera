"""Versioned budgets and budget-versus-actual variance. Exact decimals; saved versions are immutable."""
import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

PERIOD = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
CENT = Decimal("0.01")


class BudgetError(ValueError):
    pass


@dataclass(frozen=True)
class BudgetVersion:
    name: str
    version: int
    lines: dict  # (account, "YYYY-MM") -> Decimal
    created_by: str
    reason: str = ""


@dataclass(frozen=True)
class BudgetBook:
    versions: tuple = field(default=())

    def history(self, name):
        return [v for v in self.versions if v.name == name]

    def latest(self, name):
        h = self.history(name)
        if not h:
            raise BudgetError(f"unknown budget {name!r}")
        return h[-1]

    def get(self, name, version):
        match = next((v for v in self.history(name) if v.version == version), None)
        if match is None:
            raise BudgetError(f"budget {name!r} has no version {version}")
        return match

    def save(self, name, lines, created_by, reason=""):
        if not name or not name.strip():
            raise BudgetError("a budget needs a name")
        if not lines:
            raise BudgetError("a budget needs at least one line")
        for (account, period), amount in lines.items():
            if not PERIOD.match(period):
                raise BudgetError(f"invalid period {period!r}; use YYYY-MM")
            if not isinstance(amount, Decimal) or not amount.is_finite():
                raise BudgetError("budget amounts must be finite Decimals")
        frozen = dict(lines)
        history = self.history(name)
        if history:
            if history[-1].lines == frozen:
                return self, history[-1]
            if not reason or not reason.strip():
                raise BudgetError("revising a budget requires a reason")
        saved = BudgetVersion(name, len(history) + 1, frozen, created_by, reason)
        return BudgetBook(self.versions + (saved,)), saved


@dataclass(frozen=True)
class VarianceRow:
    account: str
    period: str
    budget: Decimal
    actual: Decimal
    variance: Decimal           # actual - budget
    percent: object             # variance / budget * 100, or None when the budget is zero
    budget_version: int


def variance_report(budget, actuals):
    """All budgeted lines plus any actual with no budget line (shown as unbudgeted, never dropped)."""
    keys = sorted(set(budget.lines) | set(actuals))
    rows = []
    for key in keys:
        planned = budget.lines.get(key, Decimal("0"))
        actual = actuals.get(key, Decimal("0"))
        variance = actual - planned
        percent = None if planned == 0 else (variance * 100 / planned).quantize(CENT, rounding=ROUND_HALF_UP)
        rows.append(VarianceRow(key[0], key[1], planned, actual, variance, percent, budget.version))
    return rows
