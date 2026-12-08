"""Source-backed customer profitability and vendor spending planning."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType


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


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True)
class PlanningEntry:
    entry_id: str
    entity_id: str
    kind: str
    amount: str
    occurred_on: date
    source_id: str


@dataclass(frozen=True)
class IndustryBenchmark:
    benchmark_id: str
    metric: str
    value: str
    source: str
    observed_on: date
    unit: str
    comparability_limits: str


class PlanningBook:
    """Retain source-backed planning entries and derive deterministic summaries."""

    def __init__(self):
        self._entries = {}
        self._sources = set()
        self._benchmarks = {}
        self._benchmark_sources = set()

    def add(self, entry_id, entity_id, kind, amount, occurred_on, source_id):
        values = (entry_id, entity_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise PlanningError("Entry, entity, and source IDs are required.")
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind_key not in {"customer_revenue", "customer_cost", "vendor_spend"}:
            raise PlanningError("Planning entry kind is unsupported.")
        if not isinstance(occurred_on, date):
            raise PlanningError("Planning entry date is required.")
        value = _format(_money(amount, "Planning amount"))
        entry_key, entity_key, source_key = (value.strip() for value in values)
        if entry_key in self._entries:
            raise PlanningError("Planning entry ID already exists.")
        if source_key in self._sources:
            raise PlanningError("Planning source ID was already recorded.")
        entry = PlanningEntry(entry_key, entity_key, kind_key, value, occurred_on, source_key)
        self._entries[entry.entry_id] = entry
        self._sources.add(source_key)
        return entry

    @property
    def entries(self):
        return tuple(self._entries[key] for key in sorted(self._entries))

    def customer_profitability(self, period_start, period_end):
        self._validate_period(period_start, period_end)
        result = {}
        for entry in self._in_period(period_start, period_end):
            if entry.kind not in {"customer_revenue", "customer_cost"}:
                continue
            row = result.setdefault(entry.entity_id, {"revenue": Decimal("0"), "cost": Decimal("0"),
                                                      "source_ids": []})
            row["revenue" if entry.kind == "customer_revenue" else "cost"] += Decimal(entry.amount)
            row["source_ids"].append(entry.source_id)
        return _freeze({entity_id: {"revenue": _format(row["revenue"]), "cost": _format(row["cost"]),
                                   "profit": _format(row["revenue"] - row["cost"]),
                                   "source_ids": tuple(sorted(row["source_ids"]))}
                       for entity_id, row in sorted(result.items())})

    def vendor_spending_forecast(self, period_start, period_end, as_of):
        self._validate_period(period_start, period_end)
        if not isinstance(as_of, date) or not period_start <= as_of <= period_end:
            raise PlanningError("Forecast date must be inside the planning period.")
        elapsed_days = (as_of - period_start).days + 1
        period_days = (period_end - period_start).days + 1
        totals = {}
        for entry in self._in_period(period_start, as_of):
            if entry.kind == "vendor_spend":
                row = totals.setdefault(entry.entity_id, {"amount": Decimal("0"), "source_ids": []})
                row["amount"] += Decimal(entry.amount)
                row["source_ids"].append(entry.source_id)
        return _freeze({vendor_id: {"spend_to_date": _format(row["amount"]),
                                   "projected_spend": _format(row["amount"] * period_days / elapsed_days),
                                   "source_ids": tuple(sorted(row["source_ids"]))}
                       for vendor_id, row in sorted(totals.items())})

    def add_benchmark(self, benchmark_id, metric, value, source, observed_on, unit, comparability_limits):
        values = (benchmark_id, metric, source, unit, comparability_limits)
        if any(not isinstance(item, str) or not item.strip() for item in values):
            raise PlanningError("Benchmark identity, source, unit, and comparability limits are required.")
        if not isinstance(observed_on, date):
            raise PlanningError("Benchmark observation date is required.")
        if benchmark_id.strip() in self._benchmarks:
            raise PlanningError("Benchmark ID already exists.")
        source_key = source.strip()
        if source_key in self._benchmark_sources:
            raise PlanningError("Benchmark source was already recorded.")
        benchmark = IndustryBenchmark(benchmark_id.strip(), metric.strip(),
                                      _format(_money(value, "Benchmark value")), source_key,
                                      observed_on, unit.strip(), comparability_limits.strip())
        self._benchmarks[benchmark.benchmark_id] = benchmark
        self._benchmark_sources.add(source_key)
        return benchmark

    def benchmarks(self, *, metric=None):
        if metric is not None and (not isinstance(metric, str) or not metric.strip()):
            raise PlanningError("Benchmark metric filter is invalid.")
        records = (item for item in self._benchmarks.values()
                   if metric is None or item.metric == metric.strip())
        return tuple(sorted(records, key=lambda item: (item.metric, item.observed_on, item.benchmark_id)))

    def _in_period(self, period_start, period_end):
        return (entry for entry in self._entries.values()
                if period_start <= entry.occurred_on <= period_end)

    @staticmethod
    def _validate_period(period_start, period_end):
        if not isinstance(period_start, date) or not isinstance(period_end, date) or period_start > period_end:
            raise PlanningError("Planning period is invalid.")
