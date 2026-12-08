"""Source-backed customer profitability and vendor spending planning."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


class PlanningError(ValueError):
    pass


def _money(value, label):
    if not isinstance(value, str):
        raise PlanningError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise PlanningError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount < 0:
        raise PlanningError(f"{label} must be finite and nonnegative.")
    return amount


def _format(value):
    return format(value, "f")


@dataclass(frozen=True)
class PlanningEntry:
    entry_id: str
    entity_id: str
    kind: str
    amount: str
    occurred_on: date
    source_id: str


class PlanningBook:
    """Retain source-backed planning entries and derive deterministic summaries."""

    def __init__(self):
        self._entries = {}
        self._sources = set()

    def add(self, entry_id, entity_id, kind, amount, occurred_on, source_id):
        values = (entry_id, entity_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise PlanningError("Entry, entity, and source IDs are required.")
        if kind not in {"customer_revenue", "customer_cost", "vendor_spend"}:
            raise PlanningError("Planning entry kind is unsupported.")
        if not isinstance(occurred_on, date):
            raise PlanningError("Planning entry date is required.")
        value = _format(_money(amount, "Planning amount"))
        entry_key, entity_key, source_key = (value.strip() for value in values)
        if entry_key in self._entries:
            raise PlanningError("Planning entry ID already exists.")
        if source_key in self._sources:
            raise PlanningError("Planning source ID was already recorded.")
        entry = PlanningEntry(entry_key, entity_key, kind, value, occurred_on, source_key)
        self._entries[entry.entry_id] = entry
        self._sources.add(source_key)
        return entry

    def customer_profitability(self, period_start, period_end):
        self._validate_period(period_start, period_end)
        result = {}
        for entry in self._in_period(period_start, period_end):
            if entry.kind not in {"customer_revenue", "customer_cost"}:
                continue
            row = result.setdefault(entry.entity_id, {"revenue": Decimal("0"), "cost": Decimal("0")})
            row["revenue" if entry.kind == "customer_revenue" else "cost"] += Decimal(entry.amount)
        return {entity_id: {"revenue": _format(row["revenue"]), "cost": _format(row["cost"]),
                            "profit": _format(row["revenue"] - row["cost"])}
                for entity_id, row in sorted(result.items())}

    def vendor_spending_forecast(self, period_start, period_end, as_of):
        self._validate_period(period_start, period_end)
        if not isinstance(as_of, date) or not period_start <= as_of <= period_end:
            raise PlanningError("Forecast date must be inside the planning period.")
        elapsed_days = (as_of - period_start).days + 1
        period_days = (period_end - period_start).days + 1
        totals = {}
        for entry in self._in_period(period_start, as_of):
            if entry.kind == "vendor_spend":
                totals[entry.entity_id] = totals.get(entry.entity_id, Decimal("0")) + Decimal(entry.amount)
        return {vendor_id: {"spend_to_date": _format(total),
                            "projected_spend": _format(total * period_days / elapsed_days)}
                for vendor_id, total in sorted(totals.items())}

    def _in_period(self, period_start, period_end):
        return (entry for entry in self._entries.values()
                if period_start <= entry.occurred_on <= period_end)

    @staticmethod
    def _validate_period(period_start, period_end):
        if not isinstance(period_start, date) or not isinstance(period_end, date) or period_start > period_end:
            raise PlanningError("Planning period is invalid.")
