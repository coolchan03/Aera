"""Source-backed customer profitability and vendor spending planning."""
from dataclasses import dataclass
from contextlib import closing
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
import re
import sqlite3
from types import MappingProxyType
from uuid import NAMESPACE_URL, UUID, uuid5
from .models import PostingCommand, SplitInput
from .reports import ReportSnapshot


def _uuid_key(value):
    """Canonical UUID text, so a 32-hex native GUID matches a saved receipt."""
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError):
        return value


class PlanningError(ValueError):
    pass


class SQLitePlanningStore:
    """Integrity-checked, optimistic SQLite snapshots for planning records."""

    def __init__(self, path):
        self.path = str(path)
        try:
            with closing(sqlite3.connect(self.path)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS planning_state ("
                        "book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
        except sqlite3.Error as error:
            raise PlanningError("Planning storage could not be initialized.") from error

    @staticmethod
    def _canonical(payload):
        return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"))

    def load(self, book_id):
        try:
            with closing(sqlite3.connect(self.path)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM planning_state WHERE book_id=?",
                    (book_id,)).fetchone()
            if row is None:
                return None
            revision, digest, encoded = row
            payload = json.loads(encoded)
            if (type(revision) is not int or revision < 1 or
                    sha256(self._canonical(payload).encode("utf-8")).hexdigest() != digest):
                raise PlanningError("Planning snapshot failed its integrity check.")
            return revision, payload
        except PlanningError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise PlanningError("Planning snapshot could not be read.") from error

    def save(self, book_id, expected_revision, payload):
        encoded = self._canonical(payload)
        digest = sha256(encoded.encode("utf-8")).hexdigest()
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT revision FROM planning_state WHERE book_id=?", (book_id,)).fetchone()
                current = row[0] if row else 0
                if current != expected_revision:
                    raise PlanningError("Planning book changed; reload before saving.")
                revision = current + 1
                connection.execute(
                    "INSERT INTO planning_state(book_id,revision,payload_hash,payload) VALUES(?,?,?,?) "
                    "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision, "
                    "payload_hash=excluded.payload_hash,payload=excluded.payload",
                    (book_id, revision, digest, encoded))
                connection.commit()
            return revision
        except PlanningError:
            raise
        except sqlite3.Error as error:
            raise PlanningError("Planning snapshot could not be saved.") from error


class SQLiteOverheadAllocationStore:
    """Company-scoped durable snapshots for overhead allocation workpapers."""

    def __init__(self, path):
        self._store = SQLitePlanningStore(path)

    @staticmethod
    def _key(book_id):
        return "overhead:" + book_id

    def load(self, book_id):
        return self._store.load(self._key(book_id))

    def save(self, book_id, expected_revision, payload):
        return self._store.save(self._key(book_id), expected_revision, payload)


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


def _signed_money(value, label):
    if not isinstance(value, str):
        raise PlanningError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise PlanningError(f"{label} is invalid.") from error
    if not amount.is_finite():
        raise PlanningError(f"{label} must be finite.")
    return amount


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value):
    if isinstance(value, (dict, MappingProxyType)):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item) for item in value]
    return value


def _digest(value):
    return sha256(json.dumps(_thaw(value), sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False).encode("utf-8")).hexdigest()


_GOAL_STATUS_ORDER = {"at_risk": 0, "no_forecast": 1, "on_track": 2, "met": 3}


@dataclass(frozen=True)
class GoalReview:
    review_id: str
    dashboard_digest: str
    goal_revisions: tuple
    as_of: date
    reviewed_by: str
    reviewed_on: date
    decision: str
    note: str | None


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


@dataclass(frozen=True)
class BenchmarkReview:
    review_id: str
    benchmark_id: str
    metric: str
    benchmark_value: str
    benchmark_source: str
    benchmark_observed_on: date
    actual_value: str
    actual_source_ids: tuple
    actual_observed_on: date
    unit: str
    reviewed_by: str
    reviewed_on: date
    comparable: bool
    comparability_assessment: str
    variance: str | None
    variance_percent: str | None
    report_basis: str | None = None
    report_generation: int | None = None
    report_book_hash: str | None = None
    calculation_account_ids: tuple = ()

    @property
    def actual_source_id(self):
        """Compatibility accessor for reviews containing exactly one actual source."""
        return self.actual_source_ids[0] if len(self.actual_source_ids) == 1 else None


@dataclass(frozen=True)
class FinancialGoal:
    goal_id: str
    name: str
    metric: str
    target: str
    unit: str
    period_start: date
    period_end: date
    account_ids: tuple
    revision: int


@dataclass(frozen=True)
class GoalForecast:
    forecast_id: str
    goal_id: str
    goal_revision: int
    as_of: date
    projected_amount: str
    basis: str
    generation: int
    book_hash: str
    report_period_start: date
    report_period_end: date
    actual_source_ids: tuple
    source_ids: tuple


@dataclass(frozen=True)
class PlanningForecast:
    forecast_id: str
    period_start: date
    period_end: date
    as_of: date
    budget_id: str | None
    budget_version: int | None
    budget_source_id: str | None
    projection_method: str
    coverage_source_ids: tuple
    budget_accounts: dict
    customer_profitability: dict
    vendor_spending: dict
    source_ids: tuple


@dataclass(frozen=True)
class AccountBalanceObservation:
    """A dated, externally reconciled balance for a cash or investment account."""
    account_id: str
    amount: str
    as_of: date
    source_id: str

    def __post_init__(self):
        if not isinstance(self.account_id, str) or not self.account_id.strip():
            raise PlanningError("Observed account ID is required.")
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise PlanningError("Balance source ID is required.")
        if type(self.as_of) is not date:
            raise PlanningError("Balance observation date must be a calendar date.")
        value = _signed_money(self.amount, "Observed account balance")
        object.__setattr__(self, "account_id", self.account_id.strip())
        object.__setattr__(self, "source_id", self.source_id.strip())
        object.__setattr__(self, "amount", _format(value))


@dataclass(frozen=True)
class OverheadPool:
    pool_id: str
    name: str
    amount: str
    source_id: str


@dataclass(frozen=True)
class AllocationDriverVersion:
    pool_id: str
    version: int
    driver: str
    weights: object
    source_id: str
    period_start: date | None = None
    period_end: date | None = None
    evidence_source_ids: tuple = ()


@dataclass(frozen=True)
class AllocationDriverObservation:
    observation_id: str
    pool_id: str
    driver: str
    target_id: str
    quantity: str
    occurred_on: date
    source_id: str
    reviewed_by: str


@dataclass(frozen=True)
class AllocationRun:
    run_id: str
    pool_id: str
    period_start: date
    period_end: date
    driver_version: int
    driver: str
    pool_amount: str
    allocated_total: str
    allocations: object
    target_units: object
    source_ids: tuple
    reverses_run_id: str | None = None


class OverheadAllocationBook:
    """Versioned, source-backed allocation of reviewed overhead pools."""

    _DRIVERS = {"labor_hours", "units", "revenue", "project_usage"}

    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLiteOverheadAllocationStore):
            raise PlanningError("Overhead allocation storage must use SQLiteOverheadAllocationStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PlanningError("Overhead allocation book identity is required.")
        self._store = store
        self._book_id = book_id.strip()
        self._revision = 0
        self._pools = {}
        self._pool_sources = set()
        self._drivers = {}
        self._driver_sources = set()
        self._observations = {}
        self._observation_sources = set()
        self._runs = {}
        self._run_sources = set()
        self._ledger_receipts = {}
        if store is not None:
            saved = store.load(self._book_id)
            if saved is None:
                if create is not True:
                    raise PlanningError("Durable overhead allocation book was not found.")
                self._revision = store.save(self._book_id, 0, self._payload())
            else:
                self._revision, payload = saved
                self._restore(payload)

    @property
    def revision(self):
        return self._revision

    @property
    def is_durable(self):
        return self._store is not None

    @property
    def book_id(self):
        return self._book_id

    def _payload(self):
        return {
            "pools": [{"pool_id": row.pool_id, "name": row.name,
                       "amount": row.amount, "source_id": row.source_id}
                      for row in sorted(self._pools.values(), key=lambda row: row.pool_id)],
            "drivers": [{"pool_id": row.pool_id, "version": row.version,
                         "driver": row.driver, "weights": dict(row.weights),
                         "source_id": row.source_id,
                         "period_start": row.period_start.isoformat() if row.period_start else None,
                         "period_end": row.period_end.isoformat() if row.period_end else None,
                         "evidence_source_ids": list(row.evidence_source_ids)}
                        for pool_id in sorted(self._drivers)
                        for row in self._drivers[pool_id]],
            "observations": [{"observation_id": row.observation_id, "pool_id": row.pool_id,
                              "driver": row.driver, "target_id": row.target_id,
                              "quantity": row.quantity, "occurred_on": row.occurred_on.isoformat(),
                              "source_id": row.source_id, "reviewed_by": row.reviewed_by}
                             for row in sorted(self._observations.values(),
                                               key=lambda row: row.observation_id)],
            "runs": [{"run_id": row.run_id, "pool_id": row.pool_id,
                      "period_start": row.period_start.isoformat(),
                      "period_end": row.period_end.isoformat(),
                      "driver_version": row.driver_version, "driver": row.driver,
                      "pool_amount": row.pool_amount, "allocated_total": row.allocated_total,
                      "allocations": dict(row.allocations), "target_units": dict(row.target_units),
                      "source_ids": list(row.source_ids), "reverses_run_id": row.reverses_run_id}
                     for row in self.allocations],
            "ledger_receipts": deepcopy(self._ledger_receipts),
        }

    def _restore(self, payload):
        try:
            if not isinstance(payload, dict) or set(payload) not in ({
                    "pools", "drivers", "observations", "runs"},
                    {"pools", "drivers", "observations", "runs", "ledger_receipts"}):
                raise ValueError
            receipts = payload.get("ledger_receipts", {})
            if not isinstance(receipts, dict):
                raise ValueError
            for row in payload["pools"]:
                pool = OverheadPool(row["pool_id"], row["name"], row["amount"], row["source_id"])
                if (not all(isinstance(value, str) and value.strip() for value in
                            (pool.pool_id, pool.name, pool.source_id)) or
                        pool.pool_id in self._pools or pool.source_id in self._pool_sources or
                        _money(pool.amount, "Overhead pool amount") <= 0):
                    raise ValueError
                self._pools[pool.pool_id] = pool
                self._pool_sources.add(pool.source_id)
            for row in payload["observations"]:
                observation = AllocationDriverObservation(
                    row["observation_id"], row["pool_id"], row["driver"], row["target_id"],
                    row["quantity"], date.fromisoformat(row["occurred_on"]),
                    row["source_id"], row["reviewed_by"])
                if (not all(isinstance(value, str) and value.strip() for value in
                            (observation.observation_id, observation.target_id,
                             observation.source_id, observation.reviewed_by)) or
                        observation.pool_id not in self._pools or
                        observation.driver not in self._DRIVERS or
                        observation.observation_id in self._observations or
                        observation.source_id in (self._pool_sources | self._observation_sources) or
                        _money(observation.quantity, "Driver observation quantity") <= 0):
                    raise ValueError
                self._observations[observation.observation_id] = observation
                self._observation_sources.add(observation.source_id)
            for row in payload["drivers"]:
                start = date.fromisoformat(row["period_start"]) if row["period_start"] else None
                end = date.fromisoformat(row["period_end"]) if row["period_end"] else None
                weights = row["weights"]
                driver = AllocationDriverVersion(
                    row["pool_id"], row["version"], row["driver"],
                    MappingProxyType(dict(sorted(weights.items()))), row["source_id"],
                    start, end, tuple(row["evidence_source_ids"]))
                history = self._drivers.get(driver.pool_id, [])
                if (driver.pool_id not in self._pools or driver.driver not in self._DRIVERS or
                        type(driver.version) is not int or driver.version != len(history) + 1 or
                        not isinstance(driver.source_id, str) or not driver.source_id.strip() or
                        driver.source_id in (self._pool_sources | self._driver_sources |
                                             self._observation_sources) or
                        (start is None) != (end is None) or
                        (start is not None and (start > end)) or
                        not isinstance(weights, dict) or not weights or
                        not isinstance(driver.evidence_source_ids, tuple)):
                    raise ValueError
                for target, amount in weights.items():
                    if not isinstance(target, str) or not target.strip() or _money(amount, "Driver weight") <= 0:
                        raise ValueError
                for source in driver.evidence_source_ids:
                    observation = next((item for item in self._observations.values()
                                        if item.source_id == source), None)
                    if (observation is None or observation.pool_id != driver.pool_id or
                            observation.driver != driver.driver or start is None or
                            not start <= observation.occurred_on <= end):
                        raise ValueError
                self._drivers.setdefault(driver.pool_id, []).append(driver)
                self._driver_sources.add(driver.source_id)
            for row in payload["runs"]:
                run = AllocationRun(
                    row["run_id"], row["pool_id"], date.fromisoformat(row["period_start"]),
                    date.fromisoformat(row["period_end"]), row["driver_version"], row["driver"],
                    row["pool_amount"], row["allocated_total"],
                    MappingProxyType(dict(sorted(row["allocations"].items()))),
                    MappingProxyType(dict(sorted(row["target_units"].items()))),
                    tuple(row["source_ids"]), row["reverses_run_id"])
                history = self._drivers.get(run.pool_id, [])
                if (not isinstance(run.run_id, str) or not run.run_id.strip() or
                        run.run_id in self._runs or not history or
                        run.driver_version > len(history) or
                        history[run.driver_version - 1].driver != run.driver or
                        run.period_start > run.period_end or
                        set(run.allocations) != set(run.target_units) or
                        not run.allocations or
                        sum((_signed_money(value, "Allocation amount") for value in
                             run.allocations.values()), Decimal("0")) !=
                        _signed_money(run.allocated_total, "Allocation total") or
                        _signed_money(run.pool_amount, "Overhead pool amount") == 0):
                    raise ValueError
                self._runs[run.run_id] = run
                if run.reverses_run_id is not None:
                    if run.reverses_run_id not in self._runs:
                        raise ValueError
                    original = self._runs[run.reverses_run_id]
                    if (original.reverses_run_id is not None or
                            any(item.reverses_run_id == original.run_id for item in self._runs.values()
                                if item.run_id != run.run_id) or
                            not set(original.source_ids).issubset(run.source_ids) or
                            len(run.source_ids) != len(original.source_ids) + 1 or
                            dict(run.target_units) != dict(original.target_units) or
                            any(Decimal(run.allocations[key]) != -Decimal(value)
                                for key, value in original.allocations.items())):
                        raise ValueError
                    reversal_source = run.source_ids[-1]
                    if reversal_source in self._run_sources:
                        raise ValueError
                    self._run_sources.add(reversal_source)
            for run_id, receipt in receipts.items():
                self._validate_ledger_receipt(run_id, receipt)
                if run_id not in self._runs or run_id in self._ledger_receipts:
                    raise ValueError
                self._ledger_receipts[run_id] = deepcopy(receipt)
        except (KeyError, TypeError, ValueError, InvalidOperation) as error:
            raise PlanningError("Durable overhead allocation snapshot is malformed.") from error

    def _persist(self):
        if self._store is not None:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())

    def define_pool(self, pool_id, name, amount, source_id):
        values = (pool_id, name, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise PlanningError("Pool ID, name, and reviewed source ID are required.")
        key, source = pool_id.strip(), source_id.strip()
        if key in self._pools or source in self._pool_sources:
            raise PlanningError("Overhead pool or source ID already exists.")
        value = _money(amount, "Overhead pool amount")
        if value == 0:
            raise PlanningError("Overhead pool amount must be greater than zero.")
        pool = OverheadPool(key, name.strip(), _format(value), source)
        self._pools[key] = pool
        self._pool_sources.add(source)
        try:
            self._persist()
        except Exception:
            self._pools.pop(key, None)
            self._pool_sources.discard(source)
            raise
        return pool

    def define_driver(self, pool_id, driver, weights, source_id, *,
                      period_start=None, period_end=None, evidence_source_ids=()):
        key = self._pool_key(pool_id)
        driver_key = driver.strip().lower() if isinstance(driver, str) else driver
        if driver_key not in self._DRIVERS:
            raise PlanningError("Allocation driver must be labor_hours, units, revenue, or project_usage.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise PlanningError("Reviewed driver source ID is required.")
        if source_id.strip() in self._driver_sources or source_id.strip() in self._pool_sources or source_id.strip() in self._observation_sources:
            raise PlanningError("Allocation evidence source ID was already recorded.")
        if (period_start is None) != (period_end is None) or (
                period_start is not None and
                (type(period_start) is not date or type(period_end) is not date or period_start > period_end)):
            raise PlanningError("Driver evidence period must be a complete valid date range.")
        if not isinstance(evidence_source_ids, (tuple, list)) or any(
                not isinstance(item, str) or not item.strip() or
                item.strip() not in self._observation_sources for item in evidence_source_ids):
            raise PlanningError("Driver evidence must refer to recorded observation sources.")
        evidence_rows = {row.source_id: row for row in self._observations.values()}
        for evidence_source in evidence_source_ids:
            observation = evidence_rows[evidence_source.strip()]
            if (observation.pool_id != key or observation.driver != driver_key or
                    period_start is None or not period_start <= observation.occurred_on <= period_end):
                raise PlanningError("Driver source evidence does not match the pool, driver, and period.")
        if not isinstance(weights, dict) or not weights:
            raise PlanningError("Allocation weights must be a nonempty target mapping.")
        normalized = {}
        for target, raw_weight in weights.items():
            if not isinstance(target, str) or not target.strip() or target.strip() in normalized:
                raise PlanningError("Allocation target IDs must be unique nonempty strings.")
            weight = _money(raw_weight, "Allocation driver weight")
            if weight <= 0:
                raise PlanningError("Allocation driver weights must be greater than zero.")
            normalized[target.strip()] = _format(weight)
        version = len(self._drivers.get(key, ())) + 1
        record = AllocationDriverVersion(key, version, driver_key,
                                          MappingProxyType(dict(sorted(normalized.items()))),
                                          source_id.strip(), period_start, period_end,
                                          tuple(sorted({item.strip() for item in evidence_source_ids})))
        self._drivers.setdefault(key, []).append(record)
        self._driver_sources.add(record.source_id)
        try:
            self._persist()
        except Exception:
            self._drivers[key].pop()
            if not self._drivers[key]:
                self._drivers.pop(key)
            self._driver_sources.discard(record.source_id)
            raise
        return record

    def record_driver_observation(self, *, observation_id, pool_id, driver, target_id,
                                  quantity, occurred_on, source_id, reviewed_by):
        key = self._pool_key(pool_id)
        driver_key = driver.strip().lower() if isinstance(driver, str) else driver
        values = (observation_id, target_id, source_id, reviewed_by)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise PlanningError("Observation, target, source and reviewer IDs are required.")
        if driver_key not in self._DRIVERS or type(occurred_on) is not date:
            raise PlanningError("Driver type and calendar activity date are required.")
        observation_key, target_key = observation_id.strip(), target_id.strip()
        source_key, reviewer = source_id.strip(), reviewed_by.strip()
        if observation_key in self._observations:
            raise PlanningError("Driver observation ID already exists.")
        if source_key in (self._pool_sources | self._driver_sources | self._observation_sources):
            raise PlanningError("Driver observation source ID was already recorded.")
        amount = _money(quantity, "Driver observation quantity")
        if amount <= 0:
            raise PlanningError("Driver observation quantity must be greater than zero.")
        observation = AllocationDriverObservation(observation_key, key, driver_key, target_key,
                                                  _format(amount), occurred_on, source_key, reviewer)
        self._observations[observation_key] = observation
        self._observation_sources.add(source_key)
        try:
            self._persist()
        except Exception:
            self._observations.pop(observation_key, None)
            self._observation_sources.discard(source_key)
            raise
        return observation

    def capture_time_entries(self, pool_id, time_entry_book, *, period_start, period_end):
        """Derive reviewed labor-hour observations from approved time records."""
        from .time_tracking import TimeEntryBook

        key = self._pool_key(pool_id)
        if not isinstance(time_entry_book, TimeEntryBook):
            raise PlanningError("An approved time-entry book is required.")
        if (type(period_start) is not date or type(period_end) is not date
                or period_start > period_end):
            raise PlanningError("Time-driver evidence period must be a valid date range.")
        entries = tuple(entry for entry in time_entry_book.entries
                        if period_start <= entry.occurred_on <= period_end)
        if not entries:
            raise PlanningError("No time entries exist in the requested overhead period.")
        if any(entry.status != "approved" for entry in entries):
            raise PlanningError("Every time entry in the overhead period must be approved first.")
        observations = []
        for entry in entries:
            observation_id = f"{key}:time-entry:{entry.entry_id}"
            source_id = f"{key}:time-source:{entry.source_id}"
            existing = self._observations.get(observation_id)
            if existing is not None:
                if (existing.pool_id, existing.driver, existing.target_id,
                        existing.quantity, existing.occurred_on, existing.source_id,
                        existing.reviewed_by) != (
                        key, "labor_hours", entry.job_id, entry.hours, entry.occurred_on,
                        source_id, entry.approved_by):
                    raise PlanningError("Captured time entry changed after overhead review.")
                observations.append(existing)
                continue
            observations.append(self.record_driver_observation(
                observation_id=observation_id, pool_id=key, driver="labor_hours",
                target_id=entry.job_id, quantity=entry.hours, occurred_on=entry.occurred_on,
                source_id=source_id, reviewed_by=entry.approved_by))
        return tuple(observations)

    def define_driver_from_observations(self, pool_id, driver, *, period_start,
                                        period_end, source_id):
        key = self._pool_key(pool_id)
        driver_key = driver.strip().lower() if isinstance(driver, str) else driver
        if driver_key not in self._DRIVERS:
            raise PlanningError("Unsupported allocation driver.")
        if type(period_start) is not date or type(period_end) is not date or period_start > period_end:
            raise PlanningError("Driver evidence period must be a valid inclusive date range.")
        observations = [row for row in self._observations.values()
                        if row.pool_id == key and row.driver == driver_key and
                        period_start <= row.occurred_on <= period_end]
        if not observations:
            raise PlanningError("No reviewed driver evidence exists for this pool and period.")
        weights = {}
        for row in observations:
            weights[row.target_id] = _format(Decimal(weights.get(row.target_id, "0")) +
                                             Decimal(row.quantity))
        return self.define_driver(key, driver_key, weights, source_id,
                                  period_start=period_start, period_end=period_end,
                                  evidence_source_ids=tuple(sorted(row.source_id for row in observations)))

    @property
    def allocations(self):
        return tuple(self._runs[key] for key in sorted(self._runs))

    @property
    def pools(self):
        return tuple(self._pools[key] for key in sorted(self._pools))

    @property
    def driver_history(self):
        return tuple(record for key in sorted(self._drivers)
                     for record in self._drivers[key])

    @property
    def observations(self):
        return tuple(self._observations[key] for key in sorted(self._observations))

    def allocation_rates(self, run_id):
        """Return allocated overhead and cost per reviewed driver unit by target."""
        if not isinstance(run_id, str) or not run_id.strip() or run_id.strip() not in self._runs:
            raise PlanningError("Allocation run was not found.")
        run = self._runs[run_id.strip()]
        if run.reverses_run_id is not None:
            raise PlanningError("Allocation rates are available only for an original allocation run.")
        driver = next((item for item in self._drivers[run.pool_id]
                       if item.version == run.driver_version), None)
        if driver is None:
            raise PlanningError("Allocation driver version was not found.")
        rates = {}
        for target in sorted(run.allocations):
            quantity = Decimal(driver.weights[target])
            unit_cost = (Decimal(run.allocations[target]) / quantity).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP)
            rates[target] = {
                "driver_quantity": driver.weights[target],
                "driver_unit": run.target_units[target],
                "allocated_overhead": run.allocations[target],
                "cost_per_driver_unit": _format(unit_cost),
            }
        return _freeze(rates)

    def allocate(self, pool_id, *, period_start, period_end, run_id, targets):
        key = self._pool_key(pool_id)
        if type(period_start) is not date or type(period_end) is not date or period_start > period_end:
            raise PlanningError("Allocation period must be a valid inclusive calendar-date range.")
        if not isinstance(run_id, str) or not run_id.strip() or run_id.strip() in self._runs:
            raise PlanningError("Allocation run ID is invalid or already used.")
        versions = self._drivers.get(key)
        if not versions:
            raise PlanningError("An approved allocation driver is required before a run.")
        driver = versions[-1]
        if driver.period_start is not None and (period_start, period_end) != (
                driver.period_start, driver.period_end):
            raise PlanningError("Allocation run period must match the reviewed driver evidence period.")
        if not isinstance(targets, dict) or set(targets) != set(driver.weights) or any(
                not isinstance(unit, str) or not unit.strip() for unit in targets.values()):
            raise PlanningError("Every driver target must have exactly one nonempty output unit.")
        pool = self._pools[key]
        amount = Decimal(pool.amount)
        weights = {target: Decimal(value) for target, value in driver.weights.items()}
        total_weight = sum(weights.values(), Decimal("0"))
        raw = {target: amount * weight / total_weight for target, weight in weights.items()}
        rounded = {target: value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                   for target, value in raw.items()}
        remainder = amount - sum(rounded.values(), Decimal("0"))
        if remainder:
            recipient = sorted(raw, key=lambda target: (-(raw[target] - rounded[target]), target))[0]
            rounded[recipient] += remainder
        if sum(rounded.values(), Decimal("0")) != amount:
            raise PlanningError("Allocation rounding did not reconcile to the source pool.")
        record = AllocationRun(run_id.strip(), key, period_start, period_end, driver.version,
                               driver.driver, pool.amount, _format(amount),
                               MappingProxyType({target: _format(value) for target, value in sorted(rounded.items())}),
                               MappingProxyType({target: targets[target].strip() for target in sorted(targets)}),
                               tuple(sorted((pool.source_id, driver.source_id,
                                             *driver.evidence_source_ids))))
        self._runs[record.run_id] = record
        try:
            self._persist()
        except Exception:
            self._runs.pop(record.run_id, None)
            raise
        return self._run_result(record)

    def reverse(self, run_id, reversal_id, source_id):
        if not isinstance(run_id, str) or run_id.strip() not in self._runs:
            raise PlanningError("Allocation run to reverse was not found.")
        original = self._runs[run_id.strip()]
        if original.reverses_run_id is not None:
            raise PlanningError("A reversal run cannot itself be reversed by this workflow.")
        if any(record.reverses_run_id == original.run_id for record in self._runs.values()):
            raise PlanningError("Allocation run already has a reversal.")
        if not isinstance(reversal_id, str) or not reversal_id.strip() or reversal_id.strip() in self._runs:
            raise PlanningError("Reversal ID is invalid or already used.")
        if (not isinstance(source_id, str) or not source_id.strip() or
                source_id.strip() in self._run_sources or
                source_id.strip() in self._pool_sources or
                source_id.strip() in self._driver_sources or
                source_id.strip() in original.source_ids):
            raise PlanningError("A unique reviewed reversal source is required.")
        negated = MappingProxyType({target: _format(-Decimal(amount))
                                    for target, amount in original.allocations.items()})
        record = AllocationRun(reversal_id.strip(), original.pool_id, original.period_start,
                               original.period_end, original.driver_version, original.driver,
                               _format(-Decimal(original.pool_amount)),
                               _format(-Decimal(original.allocated_total)), negated,
                               original.target_units, tuple(sorted((*original.source_ids, source_id.strip()))),
                               original.run_id)
        self._runs[record.run_id] = record
        self._run_sources.add(source_id.strip())
        try:
            self._persist()
        except Exception:
            self._runs.pop(record.run_id, None)
            self._run_sources.discard(source_id.strip())
            raise
        return self._run_result(record)

    def posting_command(self, run_id, *, company_id, currency, pool_account_id,
                        target_account_ids):
        """Build a balanced ledger reclassification for a completed allocation run."""
        if not isinstance(run_id, str) or run_id.strip() not in self._runs:
            raise PlanningError("Allocation run was not found.")
        run = self._runs[run_id.strip()]
        required = (company_id, currency, pool_account_id)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise PlanningError("Company, currency, and overhead pool ledger account are required.")
        if not isinstance(target_account_ids, dict) or set(target_account_ids) != set(run.allocations):
            raise PlanningError("Every allocated target must map to exactly one ledger account.")
        normalized = {}
        for target, account_id in target_account_ids.items():
            if not isinstance(account_id, str) or not account_id.strip():
                raise PlanningError("Target ledger account IDs must be nonempty strings.")
            normalized[target] = account_id.strip()
        pool_account = pool_account_id.strip()
        amounts = {pool_account: -Decimal(run.allocated_total)}
        for target, raw_amount in run.allocations.items():
            account_id = normalized[target]
            amounts[account_id] = amounts.get(account_id, Decimal("0")) + Decimal(raw_amount)
        amounts = {account: amount for account, amount in amounts.items() if amount != 0}
        if len(amounts) < 2 or sum(amounts.values(), Decimal("0")) != 0:
            raise PlanningError("Allocation journal must contain at least two accounts and balance exactly.")
        amount_identity = {account: _format(amount) for account, amount in sorted(amounts.items())}
        identity = json.dumps({
            "run_id": run.run_id, "company_id": company_id.strip(),
            "currency": currency.strip().upper(), "accounts": amount_identity,
            "source_ids": run.source_ids, "period_end": run.period_end.isoformat(),
        }, sort_keys=True, separators=(",", ":"))
        command_id = str(uuid5(NAMESPACE_URL, "aera-overhead-allocation:" + identity))
        evidence = ", ".join(run.source_ids)
        splits = tuple(SplitInput(account_id, _format(amount),
                                  f"Overhead pool {run.pool_id}; allocation run {run.run_id}; "
                                  f"driver {run.driver} v{run.driver_version}; sources {evidence}")
                       for account_id, amount in sorted(amounts.items()))
        return PostingCommand(command_id, company_id.strip(), run.period_end.isoformat(),
                              currency.strip().upper(),
                              f"Overhead allocation {run.run_id}", splits)

    @staticmethod
    def _validate_ledger_receipt(run_id, receipt):
        if (not isinstance(run_id, str) or not run_id.strip() or not isinstance(receipt, dict) or
                set(receipt) != {"command_id", "generation", "payload_hash",
                                 "native_transaction_id", "splits"} or
                any(not isinstance(receipt[key], str) or not receipt[key].strip()
                    for key in ("command_id", "payload_hash", "native_transaction_id")) or
                type(receipt["generation"]) is not int or receipt["generation"] < 1 or
                not re.fullmatch(r"[0-9a-f]{64}", receipt["payload_hash"]) or
                not isinstance(receipt["splits"], list) or len(receipt["splits"]) < 2):
            raise PlanningError("Overhead ledger posting receipt is invalid.")
        total = Decimal("0")
        for split in receipt["splits"]:
            if (not isinstance(split, dict) or set(split) != {"account_id", "value", "memo"} or
                    not isinstance(split["account_id"], str) or not split["account_id"].strip() or
                    not isinstance(split["value"], str) or not isinstance(split["memo"], str)):
                raise PlanningError("Overhead ledger receipt split is invalid.")
            amount = _signed_money(split["value"], "Overhead ledger split")
            if amount == 0:
                raise PlanningError("Overhead ledger receipt cannot contain a zero split.")
            total += amount
        if total != 0:
            raise PlanningError("Overhead ledger posting receipt must balance.")

    @property
    def ledger_receipts(self):
        return _freeze(deepcopy(self._ledger_receipts))

    def record_posting_receipt(self, run_id, receipt, expected_splits):
        if not isinstance(run_id, str) or run_id.strip() not in self._runs:
            raise PlanningError("Overhead allocation run was not found.")
        value = dict(receipt) if isinstance(receipt, dict) else receipt
        if not isinstance(value, dict) or not isinstance(expected_splits, (tuple, list)):
            raise PlanningError("Overhead posting receipt and splits are required.")
        value["splits"] = [dict(split) for split in expected_splits]
        self._validate_ledger_receipt(run_id.strip(), value)
        prior = self._ledger_receipts.get(run_id.strip())
        if prior is not None:
            if prior != value:
                raise PlanningError("Overhead allocation run has a conflicting ledger receipt.")
            return MappingProxyType(deepcopy(prior))
        if any(item["native_transaction_id"] == value["native_transaction_id"]
               for item in self._ledger_receipts.values()):
            raise PlanningError("Native overhead transaction is already linked to another run.")
        self._ledger_receipts[run_id.strip()] = value
        try:
            self._persist()
        except Exception:
            self._ledger_receipts.pop(run_id.strip(), None)
            raise
        return MappingProxyType(deepcopy(value))

    def reconcile_posting(self, run_id, native_transaction):
        if not isinstance(run_id, str) or run_id.strip() not in self._runs:
            raise PlanningError("Overhead allocation run was not found.")
        receipt = self._ledger_receipts.get(run_id.strip())
        if (receipt is None or not isinstance(native_transaction, dict) or
                native_transaction.get("id") != receipt["native_transaction_id"] or
                native_transaction.get("posted_on") != self._runs[run_id.strip()].period_end.isoformat()):
            raise PlanningError("Native overhead transaction does not match its saved receipt.")
        splits = native_transaction.get("splits")
        if not isinstance(splits, (tuple, list)):
            raise PlanningError("Native overhead transaction splits are invalid.")
        expected = sorted((row["account_id"], Decimal(row["value"]), row["memo"])
                          for row in receipt["splits"])
        actual = []
        for split in splits:
            amount = split.get("value") if isinstance(split, dict) else None
            if (not isinstance(split, dict) or not isinstance(amount, dict) or
                    type(amount.get("num")) is not int or type(amount.get("denom")) is not int or
                    amount["denom"] <= 0):
                raise PlanningError("Native overhead transaction amount is invalid.")
            actual.append((split.get("account_id"), Decimal(amount["num"]) /
                           Decimal(amount["denom"]), split.get("memo")))
        if sorted(actual) != expected:
            raise PlanningError("Native overhead transaction splits differ from the reviewed allocation.")
        run = self._runs[run_id.strip()]
        return _freeze({"run_id": run.run_id, "native_transaction_id": receipt["native_transaction_id"],
                        "allocated_total": run.allocated_total, "allocations": dict(run.allocations),
                        "source_ids": run.source_ids, "tied": True})

    def reconcile_report(self, report, run_ids, *, pool_account_id, target_account_ids):
        """Tie posted overhead runs to a company-ledger report and back to source totals.

        Each run must carry a saved native ledger receipt whose splits equal the
        balanced reclassification built from ``target_account_ids``. The report's
        general-ledger rows for that native transaction are summed by account and
        must equal the receipt exactly, so every target's allocated cost, cost per
        driver unit and the pool credit are read from the ledger report itself.
        """
        if not isinstance(report, ReportSnapshot):
            raise PlanningError("A company-ledger report snapshot is required.")
        if (not isinstance(run_ids, (tuple, list)) or not run_ids or
                any(not isinstance(item, str) or not item.strip() for item in run_ids) or
                len({item.strip() for item in run_ids}) != len(run_ids)):
            raise PlanningError("Overhead run IDs must be a nonempty unique sequence.")
        if not isinstance(pool_account_id, str) or not pool_account_id.strip():
            raise PlanningError("The overhead pool ledger account is required.")
        pool_account = pool_account_id.strip()
        if not isinstance(target_account_ids, dict) or not target_account_ids:
            raise PlanningError("Target ledger accounts are required.")
        accounts = {}
        for target, account_id in target_account_ids.items():
            if (not isinstance(target, str) or not isinstance(account_id, str) or
                    not account_id.strip()):
                raise PlanningError("Target ledger account IDs must be nonempty strings.")
            accounts[target] = account_id.strip()
        if (len(set(accounts.values())) != len(accounts) or pool_account in accounts.values()):
            raise PlanningError(
                "Ledger reconciliation needs one distinct ledger account per target and for the pool.")
        rows_by_transaction = {}
        for row in report.general_ledger:
            transaction_id, separator, _split = row["source_id"].rpartition(":")
            if separator:
                rows_by_transaction.setdefault(_uuid_key(transaction_id), []).append(row)
        targets = {}
        pools = {}
        report_sources = set()
        for run_id in (item.strip() for item in run_ids):
            run = self._runs.get(run_id)
            if run is None:
                raise PlanningError("Overhead allocation run was not found.")
            if set(run.allocations) - set(accounts):
                raise PlanningError("Every allocated target must map to a ledger account.")
            receipt = self._ledger_receipts.get(run_id)
            if receipt is None:
                raise PlanningError("Overhead run has no saved native ledger receipt.")
            expected_command = self.posting_command(
                run_id, company_id="reconcile", currency="USD", pool_account_id=pool_account,
                target_account_ids={target: accounts[target] for target in run.allocations})
            expected = {split.account_id: Decimal(split.value) for split in expected_command.splits}
            saved = {}
            for split in receipt["splits"]:
                saved[split["account_id"]] = saved.get(split["account_id"], Decimal("0")) + Decimal(
                    split["value"])
            if saved != expected:
                raise PlanningError("Saved overhead receipt was posted to different ledger accounts.")
            ledger_rows = rows_by_transaction.get(_uuid_key(receipt["native_transaction_id"]), [])
            if not ledger_rows:
                raise PlanningError("Posted overhead run is missing from the ledger report.")
            ledger = {}
            for row in ledger_rows:
                if row["posted_on"] != run.period_end.isoformat():
                    raise PlanningError("Ledger report date differs from the overhead run period end.")
                ledger[row["account_id"]] = ledger.get(row["account_id"], Decimal("0")) + Decimal(
                    row["amount"])
                report_sources.add(row["source_id"])
            if ledger != expected:
                raise PlanningError("Ledger report amounts differ from the posted overhead run.")
            if run.reverses_run_id is None:
                rates = self.allocation_rates(run_id)
            else:
                rates = self.allocation_rates(run.reverses_run_id)
            for target, amount in run.allocations.items():
                ledger_amount = ledger.get(accounts[target], Decimal("0"))
                if ledger_amount != Decimal(amount):
                    raise PlanningError("Ledger target amount differs from its allocation.")
                row = targets.setdefault(target, {
                    "ledger_allocated": Decimal("0"), "units": Decimal("0"), "unit": None,
                    "account_id": accounts[target], "runs": []})
                unit = rates[target]["driver_unit"]
                if row["unit"] is not None and row["unit"] != unit:
                    raise PlanningError("Overhead runs use incomparable driver units for this target.")
                row["unit"] = unit
                row["ledger_allocated"] += ledger_amount
                if run.reverses_run_id is None:
                    row["units"] += Decimal(rates[target]["driver_quantity"])
                else:
                    row["units"] -= Decimal(rates[target]["driver_quantity"])
                row["runs"].append(run.run_id)
            pool = self._pools[run.pool_id]
            pool_row = pools.setdefault(run.pool_id, {
                "source_total": Decimal("0"), "ledger_relieved": Decimal("0"),
                "allocated": Decimal("0"), "source_ids": set()})
            pool_row["source_total"] += Decimal(run.pool_amount)
            pool_row["ledger_relieved"] -= ledger.get(pool_account, Decimal("0"))
            pool_row["allocated"] += sum((Decimal(value) for value in run.allocations.values()),
                                         Decimal("0"))
            pool_row["source_ids"].update(run.source_ids)
            pool_row["source_ids"].add(pool.source_id)
        for pool_id, row in pools.items():
            if not row["source_total"] == row["ledger_relieved"] == row["allocated"]:
                raise PlanningError(f"Overhead pool {pool_id} does not reconcile to its source total.")
        target_summary = {}
        for target, row in sorted(targets.items()):
            per_unit = ((row["ledger_allocated"] / row["units"]).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP) if row["units"] else Decimal("0"))
            target_summary[target] = {
                "account_id": row["account_id"], "ledger_allocated": _format(row["ledger_allocated"]),
                "driver_units": format(row["units"].normalize(), "f"), "unit": row["unit"],
                "cost_per_driver_unit": _format(per_unit), "run_ids": tuple(row["runs"])}
        return _freeze({
            "basis": report.basis, "generation": report.generation, "book_hash": report.book_hash,
            "targets": target_summary,
            "pools": {pool_id: {"source_total": _format(row["source_total"]),
                                "ledger_relieved": _format(row["ledger_relieved"]),
                                "allocated": _format(row["allocated"]),
                                "source_ids": tuple(sorted(row["source_ids"]))}
                      for pool_id, row in sorted(pools.items())},
            "report_source_ids": tuple(sorted(report_sources)), "tied": True})

    @staticmethod
    def _run_result(record):
        return _freeze({"run_id": record.run_id, "pool_id": record.pool_id,
                        "period_start": record.period_start.isoformat(),
                        "period_end": record.period_end.isoformat(),
                        "driver_version": record.driver_version, "driver": record.driver,
                        "pool_amount": record.pool_amount, "allocated_total": record.allocated_total,
                        "allocations": dict(record.allocations), "target_units": dict(record.target_units),
                        "source_ids": record.source_ids, "reverses_run_id": record.reverses_run_id})

    def _pool_key(self, pool_id):
        if not isinstance(pool_id, str) or pool_id.strip() not in self._pools:
            raise PlanningError("Overhead pool was not found.")
        return pool_id.strip()


class PlanningBook:
    """Retain source-backed planning entries and derive deterministic summaries."""

    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLitePlanningStore):
            raise PlanningError("Planning storage must use SQLitePlanningStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise PlanningError("Planning book identity is required.")
        self._store = store
        self._book_id = book_id.strip()
        self._revision = 0
        self._entries = {}
        self._sources = set()
        self._benchmarks = {}
        self._benchmark_sources = set()
        self._benchmark_reviews = {}
        self._goal_versions = {}
        self._goal_forecasts = {}
        self._planning_forecasts = {}
        self._goal_evaluations = {}
        self._goal_reviews = {}
        if store is not None:
            saved = store.load(self._book_id)
            if saved is None:
                if create is not True:
                    raise PlanningError("Durable planning book was not found.")
                self._revision = store.save(self._book_id, 0, self._payload())
            else:
                self._revision, payload = saved
                self._restore(payload)

    @property
    def revision(self):
        return self._revision

    def _payload(self):
        return {
            "entries": [{"entry_id": row.entry_id, "entity_id": row.entity_id,
                         "kind": row.kind, "amount": row.amount,
                         "occurred_on": row.occurred_on.isoformat(), "source_id": row.source_id}
                        for row in self.entries],
            "benchmarks": [{"benchmark_id": row.benchmark_id, "metric": row.metric,
                            "value": row.value, "source": row.source,
                            "observed_on": row.observed_on.isoformat(), "unit": row.unit,
                            "comparability_limits": row.comparability_limits}
                           for row in self.benchmarks()],
            "benchmark_reviews": [{
                "review_id": row.review_id, "benchmark_id": row.benchmark_id,
                "metric": row.metric, "benchmark_value": row.benchmark_value,
                "benchmark_source": row.benchmark_source,
                "benchmark_observed_on": row.benchmark_observed_on.isoformat(),
                "actual_value": row.actual_value, "actual_source_ids": list(row.actual_source_ids),
                "actual_observed_on": row.actual_observed_on.isoformat(), "unit": row.unit,
                "reviewed_by": row.reviewed_by, "reviewed_on": row.reviewed_on.isoformat(),
                "comparable": row.comparable,
                "comparability_assessment": row.comparability_assessment,
                "variance": row.variance, "variance_percent": row.variance_percent,
                "report_basis": row.report_basis, "report_generation": row.report_generation,
                "report_book_hash": row.report_book_hash,
                "calculation_account_ids": list(row.calculation_account_ids),
            } for row in self.benchmark_reviews],
            "goals": [{"goal_id": row.goal_id, "name": row.name, "metric": row.metric,
                       "target": row.target, "unit": row.unit,
                       "period_start": row.period_start.isoformat(),
                       "period_end": row.period_end.isoformat(),
                       "account_ids": list(row.account_ids), "revision": row.revision}
                      for row in self.goal_history],
            "goal_forecasts": [{
                "forecast_id": row.forecast_id, "goal_id": row.goal_id,
                "goal_revision": row.goal_revision, "as_of": row.as_of.isoformat(),
                "projected_amount": row.projected_amount, "basis": row.basis,
                "generation": row.generation, "book_hash": row.book_hash,
                "report_period_start": row.report_period_start.isoformat(),
                "report_period_end": row.report_period_end.isoformat(),
                "actual_source_ids": list(row.actual_source_ids),
                "source_ids": list(row.source_ids),
            } for row in self.goal_forecasts],
            "planning_forecasts": [{
                "forecast_id": row.forecast_id,
                "period_start": row.period_start.isoformat(),
                "period_end": row.period_end.isoformat(), "as_of": row.as_of.isoformat(),
                "budget_id": row.budget_id, "budget_version": row.budget_version,
                "budget_source_id": row.budget_source_id,
                "projection_method": row.projection_method,
                "coverage_source_ids": list(row.coverage_source_ids),
                "budget_accounts": {key: dict(value) for key, value in row.budget_accounts.items()},
                "customer_profitability": {key: dict(value) for key, value in row.customer_profitability.items()},
                "vendor_spending": {key: dict(value) for key, value in row.vendor_spending.items()},
                "source_ids": list(row.source_ids),
            } for row in self.planning_forecasts],
            "goal_reviews": [{
                "review_id": row.review_id, "dashboard_digest": row.dashboard_digest,
                "goal_revisions": [list(item) for item in row.goal_revisions],
                "as_of": row.as_of.isoformat(), "reviewed_by": row.reviewed_by,
                "reviewed_on": row.reviewed_on.isoformat(), "decision": row.decision,
                "note": row.note,
            } for row in self.goal_reviews],
        }

    def _restore(self, payload):
        try:
            base_keys = {"entries", "benchmarks", "goals"}
            optional_keys = {"goal_forecasts", "planning_forecasts", "benchmark_reviews",
                             "goal_reviews"}
            if (not isinstance(payload, dict) or not base_keys.issubset(payload) or
                    set(payload) - base_keys - optional_keys):
                raise ValueError
            for row in payload["entries"]:
                entry = PlanningEntry(row["entry_id"], row["entity_id"], row["kind"],
                                      row["amount"], date.fromisoformat(row["occurred_on"]),
                                      row["source_id"])
                if (entry.entry_id in self._entries or entry.source_id in self._sources or
                        entry.kind not in {"customer_revenue", "customer_cost", "target_revenue",
                                           "target_cost", "vendor_spend"}):
                    raise ValueError
                _money(entry.amount, "Planning amount")
                self._entries[entry.entry_id] = entry
                self._sources.add(entry.source_id)
            for row in payload["benchmarks"]:
                benchmark = IndustryBenchmark(
                    row["benchmark_id"], row["metric"], row["value"], row["source"],
                    date.fromisoformat(row["observed_on"]), row["unit"], row["comparability_limits"])
                if (benchmark.benchmark_id in self._benchmarks or
                        benchmark.source in self._benchmark_sources or benchmark.source in self._sources):
                    raise ValueError
                _money(benchmark.value, "Benchmark value")
                self._benchmarks[benchmark.benchmark_id] = benchmark
                self._benchmark_sources.add(benchmark.source)
                self._sources.add(benchmark.source)
            for row in payload.get("benchmark_reviews", []):
                actual_sources = row.get("actual_source_ids")
                if actual_sources is None:
                    actual_sources = [row["actual_source_id"]]
                review = BenchmarkReview(
                    row["review_id"], row["benchmark_id"], row["metric"],
                    row["benchmark_value"], row["benchmark_source"],
                    date.fromisoformat(row["benchmark_observed_on"]), row["actual_value"],
                    tuple(actual_sources), date.fromisoformat(row["actual_observed_on"]),
                    row["unit"], row["reviewed_by"], date.fromisoformat(row["reviewed_on"]),
                    row["comparable"], row["comparability_assessment"], row["variance"],
                    row["variance_percent"], row.get("report_basis"),
                    row.get("report_generation"), row.get("report_book_hash"),
                    tuple(row.get("calculation_account_ids", ())))
                benchmark = self._benchmarks.get(review.benchmark_id)
                if (not isinstance(review.review_id, str) or not review.review_id.strip() or
                        review.review_id in self._benchmark_reviews or benchmark is None or
                        review.metric != benchmark.metric or review.benchmark_value != benchmark.value or
                        review.benchmark_source != benchmark.source or
                        review.benchmark_observed_on != benchmark.observed_on or
                        review.unit != benchmark.unit or not review.actual_source_ids or
                        len(set(review.actual_source_ids)) != len(review.actual_source_ids) or
                        any(not isinstance(source, str) or not source.strip()
                            for source in review.actual_source_ids) or
                        (review.report_basis is None and
                         not set(review.actual_source_ids) <= self._sources) or
                        not isinstance(review.calculation_account_ids, tuple) or
                        any(not isinstance(account, str) or not account.strip()
                            for account in review.calculation_account_ids) or
                        (review.report_basis is None) != (review.report_generation is None) or
                        (review.report_basis is None) != (review.report_book_hash is None) or
                        (review.report_basis is not None and
                         (review.report_basis not in {"cash", "accrual", "tax"} or
                          type(review.report_generation) is not int or review.report_generation < 0 or
                          not isinstance(review.report_book_hash, str) or
                          not re.fullmatch(r"[0-9a-f]{64}", review.report_book_hash))) or
                        type(review.comparable) is not bool or
                        any(type(value) is not date for value in
                            (review.benchmark_observed_on, review.actual_observed_on, review.reviewed_on)) or
                        any(not isinstance(value, str) or not value.strip() for value in
                            (review.reviewed_by, review.comparability_assessment))):
                    raise ValueError
                _money(review.benchmark_value, "Benchmark value")
                actual = _signed_money(review.actual_value, "Benchmark actual")
                expected_variance = (actual - Decimal(review.benchmark_value)
                                     if review.comparable else None)
                if (review.comparable != (review.variance is not None) or
                        (expected_variance is None) != (review.variance is None)):
                    raise ValueError
                if review.variance is not None:
                    if _signed_money(review.variance, "Benchmark variance") != expected_variance:
                        raise ValueError
                if review.variance_percent is not None:
                    percentage = _signed_money(review.variance_percent,
                                               "Benchmark variance percentage")
                    if not Decimal(review.benchmark_value) or percentage != (
                            expected_variance / Decimal(review.benchmark_value) *
                            Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
                        raise ValueError
                self._benchmark_reviews[review.review_id] = review
            grouped = {}
            for row in payload["goals"]:
                goal = FinancialGoal(row["goal_id"], row["name"], row["metric"], row["target"],
                                     row["unit"], date.fromisoformat(row["period_start"]),
                                     date.fromisoformat(row["period_end"]),
                                     tuple(row["account_ids"]), row["revision"])
                history = grouped.get(goal.goal_id, [])
                if (not isinstance(goal.goal_id, str) or not goal.goal_id.strip() or
                        not isinstance(goal.name, str) or not goal.name.strip() or
                        goal.metric not in {"net_profit", "cash_balance", "roi"} or
                        goal.unit != ("percent" if goal.metric == "roi" else "currency") or
                        type(goal.period_start) is not date or type(goal.period_end) is not date or
                        goal.period_start > goal.period_end or
                        not isinstance(goal.account_ids, tuple) or
                        any(not isinstance(account, str) or not account.strip()
                            for account in goal.account_ids) or
                        len(set(goal.account_ids)) != len(goal.account_ids) or
                        (goal.metric == "cash_balance" and not goal.account_ids) or
                        (goal.metric == "roi" and not goal.account_ids) or
                        (goal.metric == "net_profit" and goal.account_ids) or
                        type(goal.revision) is not int or
                        goal.revision != (history[-1].revision + 1 if history else 1)):
                    raise ValueError
                amount = _signed_money(goal.target, "Goal target")
                if goal.metric == "cash_balance" and amount < 0:
                    raise ValueError
                grouped.setdefault(goal.goal_id, []).append(goal)
            self._goal_versions = grouped
            for row in payload.get("goal_forecasts", []):
                forecast = GoalForecast(
                    row["forecast_id"], row["goal_id"], row["goal_revision"],
                    date.fromisoformat(row["as_of"]), row["projected_amount"], row["basis"],
                    row["generation"], row["book_hash"],
                    date.fromisoformat(row["report_period_start"]),
                    date.fromisoformat(row["report_period_end"]),
                    tuple(row["actual_source_ids"]), tuple(row["source_ids"]))
                if (not isinstance(forecast.forecast_id, str) or not forecast.forecast_id.strip() or
                        forecast.forecast_id in self._goal_forecasts or
                        forecast.goal_id not in self._goal_versions or
                        type(forecast.goal_revision) is not int or forecast.goal_revision < 1 or
                        forecast.goal_revision > len(self._goal_versions[forecast.goal_id]) or
                        (forecast.report_period_start, forecast.report_period_end) != (
                            self._goal_versions[forecast.goal_id][forecast.goal_revision - 1].period_start,
                            forecast.as_of) or
                        type(forecast.as_of) is not date or type(forecast.report_period_start) is not date or
                        type(forecast.report_period_end) is not date or
                        forecast.report_period_start > forecast.as_of or
                        forecast.as_of > forecast.report_period_end or
                        forecast.basis not in {"cash", "accrual", "tax"} or
                        type(forecast.generation) is not int or forecast.generation < 0 or
                        not isinstance(forecast.book_hash, str) or
                        not re.fullmatch(r"[0-9a-f]{64}", forecast.book_hash) or
                        not forecast.source_ids or len(set(forecast.source_ids)) != len(forecast.source_ids) or
                        any(not isinstance(source, str) or not source.strip()
                            for source in forecast.source_ids) or
                        len(set(forecast.actual_source_ids)) != len(forecast.actual_source_ids) or
                        any(not isinstance(source, str) or not source.strip()
                            for source in forecast.actual_source_ids)):
                    raise ValueError
                _signed_money(forecast.projected_amount, "Forecast amount")
                if (set(forecast.source_ids) & set(forecast.actual_source_ids) or
                        not forecast.actual_source_ids):
                    raise ValueError
                self._goal_forecasts[forecast.forecast_id] = forecast
            for row in payload.get("planning_forecasts", []):
                forecast = PlanningForecast(
                    row["forecast_id"], date.fromisoformat(row["period_start"]),
                    date.fromisoformat(row["period_end"]), date.fromisoformat(row["as_of"]),
                    row["budget_id"], row["budget_version"], row["budget_source_id"],
                    row["projection_method"], tuple(row["coverage_source_ids"]),
                    _freeze(row["budget_accounts"]),
                    _freeze(row["customer_profitability"]), _freeze(row["vendor_spending"]),
                    tuple(row["source_ids"]))
                if (not isinstance(forecast.forecast_id, str) or not forecast.forecast_id.strip() or
                        forecast.forecast_id in self._planning_forecasts or
                        type(forecast.period_start) is not date or type(forecast.period_end) is not date or
                        type(forecast.as_of) is not date or forecast.period_start > forecast.as_of or
                        forecast.as_of > forecast.period_end or
                        forecast.projection_method != "calendar_day_run_rate" or
                        not forecast.coverage_source_ids or
                        len(set(forecast.coverage_source_ids)) != len(forecast.coverage_source_ids) or
                        any(not isinstance(source, str) or not source.strip()
                            for source in forecast.coverage_source_ids) or
                        not forecast.source_ids or len(set(forecast.source_ids)) != len(forecast.source_ids) or
                        any(not isinstance(source, str) or not source.strip() for source in forecast.source_ids) or
                        ((forecast.budget_id is None) != (forecast.budget_version is None)) or
                        ((forecast.budget_id is None) != (forecast.budget_source_id is None)) or
                        (forecast.budget_version is not None and
                         (type(forecast.budget_version) is not int or forecast.budget_version < 1))):
                    raise ValueError
                self._planning_forecasts[forecast.forecast_id] = forecast
            for row in payload.get("goal_reviews", []):
                review = GoalReview(
                    row["review_id"], row["dashboard_digest"],
                    tuple((item[0], item[1]) for item in row["goal_revisions"]),
                    date.fromisoformat(row["as_of"]), row["reviewed_by"],
                    date.fromisoformat(row["reviewed_on"]), row["decision"], row["note"])
                if (not isinstance(review.review_id, str) or not review.review_id.strip() or
                        review.review_id != review.review_id.strip() or
                        review.review_id in self._goal_reviews or
                        review.decision not in {"approved", "changes_requested"} or
                        not isinstance(review.dashboard_digest, str) or
                        not re.fullmatch(r"[0-9a-f]{64}", review.dashboard_digest) or
                        not isinstance(review.reviewed_by, str) or not review.reviewed_by.strip() or
                        review.reviewed_by != review.reviewed_by.strip() or
                        (review.note is not None and (not isinstance(review.note, str) or
                                                      not review.note.strip())) or
                        (review.decision == "changes_requested" and review.note is None) or
                        not review.goal_revisions or
                        any(not isinstance(goal_id, str) or not goal_id or
                            type(revision) is not int or revision < 1
                            for goal_id, revision in review.goal_revisions) or
                        len({goal_id for goal_id, _ in review.goal_revisions}) !=
                        len(review.goal_revisions) or
                        list(review.goal_revisions) != sorted(review.goal_revisions) or
                        any(item.dashboard_digest == review.dashboard_digest and
                            item.reviewed_by.casefold() == review.reviewed_by.casefold()
                            for item in self._goal_reviews.values()) or
                        review.reviewed_on < review.as_of):
                    raise ValueError
                self._goal_reviews[review.review_id] = review
        except (KeyError, TypeError, ValueError, InvalidOperation) as error:
            raise PlanningError("Durable planning snapshot is malformed.") from error

    def _persist(self):
        if self._store is not None:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())

    def add(self, entry_id, entity_id, kind, amount, occurred_on, source_id):
        values = (entry_id, entity_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise PlanningError("Entry, entity, and source IDs are required.")
        kind_key = kind.strip() if isinstance(kind, str) else kind
        if kind_key not in {"customer_revenue", "customer_cost", "target_revenue",
                            "target_cost", "vendor_spend"}:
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
        try:
            self._persist()
        except Exception:
            self._entries.pop(entry.entry_id, None)
            self._sources.discard(source_key)
            raise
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

    def target_profitability_with_overhead(self, period_start, period_end,
                                           overhead_book, run_ids):
        """Reconcile source-backed target profit after reviewed overhead runs."""
        self._validate_period(period_start, period_end)
        if (not isinstance(overhead_book, OverheadAllocationBook) or
                overhead_book.book_id != self._book_id):
            raise PlanningError("Profitability and overhead books must share a company identity.")
        if (not isinstance(run_ids, (tuple, list)) or
                any(not isinstance(item, str) or not item.strip() for item in run_ids) or
                len({item.strip() for item in run_ids}) != len(run_ids)):
            raise PlanningError("Overhead run IDs must be a unique sequence.")
        result = {}

        def target_row(target_id):
            return result.setdefault(target_id, {
                "revenue": Decimal("0"), "direct_cost": Decimal("0"),
                "allocated_overhead": Decimal("0"), "units": Decimal("0"),
                "unit": None, "source_ids": set()})

        for entry in self._in_period(period_start, period_end):
            if entry.kind not in {"customer_revenue", "customer_cost", "target_revenue", "target_cost"}:
                continue
            row = target_row(entry.entity_id)
            row["revenue" if entry.kind in {"customer_revenue", "target_revenue"}
                else "direct_cost"] += Decimal(entry.amount)
            row["source_ids"].add(entry.source_id)
        runs = {run.run_id: run for run in overhead_book.allocations}
        for run_id in (item.strip() for item in run_ids):
            run = runs.get(run_id)
            if run is None:
                raise PlanningError("Overhead allocation run was not found.")
            if run.period_start < period_start or run.period_end > period_end:
                continue
            if run.reverses_run_id is None:
                rates = overhead_book.allocation_rates(run_id)
            else:
                original_rates = overhead_book.allocation_rates(run.reverses_run_id)
                rates = {target: {**dict(rate),
                                  "allocated_overhead": format(-Decimal(rate["allocated_overhead"]), "f")}
                         for target, rate in original_rates.items()}
            for target, amount in run.allocations.items():
                row = target_row(target)
                row["allocated_overhead"] += Decimal(amount)
                rate = rates[target]
                if row["unit"] is not None and row["unit"] != rate["driver_unit"]:
                    raise PlanningError("Overhead runs use incomparable driver units for this target.")
                row["unit"] = rate["driver_unit"]
                if run.reverses_run_id is None:
                    row["units"] += Decimal(rate["driver_quantity"])
                row["source_ids"].update(run.source_ids)
                row["source_ids"].add(f"overhead-run:{run.run_id}")
        summary = {}
        for target, row in sorted(result.items()):
            rate = (row["allocated_overhead"] / row["units"]).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP) if row["units"] else Decimal("0")
            summary[target] = {
                "revenue": _format(row["revenue"]), "direct_cost": _format(row["direct_cost"]),
                "allocated_overhead": _format(row["allocated_overhead"]),
                "profit": _format(row["revenue"] - row["direct_cost"] - row["allocated_overhead"]),
                "overhead_cost_per_unit": _format(rate), "unit": row["unit"],
                "source_ids": tuple(sorted(row["source_ids"])),
            }
        return _freeze(summary)

    def customer_profitability_with_overhead(self, period_start, period_end,
                                             overhead_book, run_ids):
        """Customer-named compatibility entry point for target profitability."""
        return self.target_profitability_with_overhead(
            period_start, period_end, overhead_book, run_ids)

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

    def forecast_plan(self, forecast_id, period_start, period_end, as_of, *,
                      budget_book=None, budget_id=None, budget_actuals=None,
                      budget_actual_source_ids=(), coverage_source_ids=()):
        """Save a source-linked combined budget, customer and vendor forecast snapshot."""
        if not isinstance(forecast_id, str) or not forecast_id.strip():
            raise PlanningError("Forecast ID is required.")
        forecast_key = forecast_id.strip()
        if forecast_key in self._planning_forecasts:
            raise PlanningError("Planning forecast ID already exists.")
        self._validate_period(period_start, period_end)
        if type(as_of) is not date or not period_start <= as_of <= period_end:
            raise PlanningError("Forecast date must be inside the planning period.")
        if (not isinstance(coverage_source_ids, (tuple, list, set, frozenset)) or
                not coverage_source_ids or any(not isinstance(source, str) or not source.strip()
                                               for source in coverage_source_ids)):
            raise PlanningError("Forecast requires source IDs proving actual coverage through its as-of date.")
        coverage_sources = tuple(sorted({source.strip() for source in coverage_source_ids}))
        if len(coverage_sources) != len(coverage_source_ids):
            raise PlanningError("Coverage source IDs must be unique.")
        budget_snapshot = {}
        budget_ref_id = budget_version = budget_source_id = None
        source_ids = set()
        if (budget_book is None) != (budget_id is None):
            raise PlanningError("Budget book and budget ID must be supplied together.")
        if budget_book is not None:
            from .budgets import BudgetBook, BudgetError
            if not isinstance(budget_book, BudgetBook):
                raise PlanningError("A versioned BudgetBook is required.")
            try:
                version = budget_book.latest(budget_id)
                if (version.period_start, version.period_end) != (period_start, period_end):
                    raise PlanningError("Budget period does not match the combined forecast period.")
                if not isinstance(budget_actuals, dict):
                    raise PlanningError("Budget actual-to-date values are required.")
                if (not isinstance(budget_actual_source_ids, (tuple, list, set, frozenset)) or
                        not budget_actual_source_ids or any(not isinstance(source, str) or not source.strip()
                                                            for source in budget_actual_source_ids)):
                    raise PlanningError("Budget actuals require source IDs.")
                actual_sources = {source.strip() for source in budget_actual_source_ids}
                if len(actual_sources) != len(budget_actual_source_ids):
                    raise PlanningError("Budget actual source IDs must be unique.")
                raw_budget = budget_book.forecast(budget_id, as_of, budget_actuals)
            except BudgetError as error:
                raise PlanningError("Budget forecast could not be calculated.") from error
            budget_ref_id, budget_version, budget_source_id = (
                version.budget_id, version.version, version.source_id)
            source_ids.add(version.source_id)
            source_ids.update(actual_sources)
            for account, values in raw_budget["accounts"].items():
                budget_snapshot[account] = dict(values)
                # Actual amounts are supplied as inputs; callers identify their source IDs
                # with source IDs stored in PlanningBook entries below.
        elif budget_actuals is not None or budget_actual_source_ids:
            raise PlanningError("Budget actuals require a budget book and budget ID.")
        period_sources = {entry.source_id for entry in self._in_period(period_start, as_of)}
        if source_ids & period_sources:
            raise PlanningError("Budget and planning source IDs must be unique across forecast inputs.")
        source_ids.update(period_sources)
        if set(coverage_sources) & source_ids:
            raise PlanningError("Coverage evidence must be distinct from forecast amount sources.")
        if not source_ids:
            raise PlanningError("Combined forecast requires budget or planning source records.")
        customers = self.customer_profitability(period_start, as_of)
        vendors = self.vendor_spending_forecast(period_start, period_end, as_of)
        forecast = PlanningForecast(
            forecast_key, period_start, period_end, as_of, budget_ref_id, budget_version,
            budget_source_id, "calendar_day_run_rate", coverage_sources,
            _freeze(budget_snapshot), customers, vendors,
            tuple(sorted(source_ids | set(coverage_sources))))
        self._planning_forecasts[forecast.forecast_id] = forecast
        try:
            self._persist()
        except Exception:
            self._planning_forecasts.pop(forecast.forecast_id, None)
            raise
        return forecast

    def compare_planning_forecasts(self, left_forecast_id, right_forecast_id):
        if any(not isinstance(value, str) or not value.strip()
               for value in (left_forecast_id, right_forecast_id)):
            raise PlanningError("Forecast IDs are required.")
        left = self._planning_forecasts.get(left_forecast_id.strip())
        right = self._planning_forecasts.get(right_forecast_id.strip())
        if left is None or right is None:
            raise PlanningError("Planning forecast was not found.")
        if (left.period_start, left.period_end, left.as_of) != (
                right.period_start, right.period_end, right.as_of):
            raise PlanningError("Forecasts must share a period and as-of date to compare.")

        def compare_rows(left_rows, right_rows, fields):
            changes = {}
            for entity_id in sorted(set(left_rows) | set(right_rows)):
                left_row = left_rows.get(entity_id, {})
                right_row = right_rows.get(entity_id, {})
                row_changes = {}
                for field in fields:
                    before = Decimal(left_row.get(field, "0"))
                    after = Decimal(right_row.get(field, "0"))
                    row_changes[field] = {"left": _format(before), "right": _format(after),
                                          "change": _format(after - before)}
                changes[entity_id] = row_changes
            return changes

        budget_changes = compare_rows(
            left.budget_accounts, right.budget_accounts,
            ("budget", "actual_to_date", "projected", "variance"))
        customer_changes = compare_rows(
            left.customer_profitability, right.customer_profitability,
            ("revenue", "cost", "profit"))
        vendor_changes = compare_rows(
            left.vendor_spending, right.vendor_spending,
            ("spend_to_date", "projected_spend"))
        return _freeze({
            "left_forecast_id": left.forecast_id, "right_forecast_id": right.forecast_id,
            "period_start": left.period_start.isoformat(),
            "period_end": left.period_end.isoformat(), "as_of": left.as_of.isoformat(),
            "budget_versions": {"left": left.budget_version, "right": right.budget_version},
            "budget_accounts": budget_changes,
            "customer_profitability": customer_changes,
            "vendor_spending": vendor_changes,
            "left_source_ids": left.source_ids, "right_source_ids": right.source_ids,
        })

    def add_benchmark(self, benchmark_id, metric, value, source, observed_on, unit, comparability_limits):
        values = (benchmark_id, metric, source, unit, comparability_limits)
        if any(not isinstance(item, str) or not item.strip() for item in values):
            raise PlanningError("Benchmark identity, source, unit, and comparability limits are required.")
        if not isinstance(observed_on, date):
            raise PlanningError("Benchmark observation date is required.")
        if benchmark_id.strip() in self._benchmarks:
            raise PlanningError("Benchmark ID already exists.")
        source_key = source.strip()
        if source_key in self._benchmark_sources or source_key in self._sources:
            raise PlanningError("Benchmark source was already recorded.")
        benchmark = IndustryBenchmark(benchmark_id.strip(), metric.strip(),
                                      _format(_money(value, "Benchmark value")), source_key,
                                      observed_on, unit.strip(), comparability_limits.strip())
        self._benchmarks[benchmark.benchmark_id] = benchmark
        self._benchmark_sources.add(source_key)
        self._sources.add(source_key)
        try:
            self._persist()
        except Exception:
            self._benchmarks.pop(benchmark.benchmark_id, None)
            self._benchmark_sources.discard(source_key)
            self._sources.discard(source_key)
            raise
        return benchmark

    def define_goal(self, goal_id, name, metric, target, period_start, period_end, *, account_ids=()):
        values = (goal_id, name, metric)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise PlanningError("Goal ID, name and metric are required.")
        metric_key = metric.strip()
        if metric_key not in {"net_profit", "cash_balance", "roi"}:
            raise PlanningError("Financial goal metric is unsupported.")
        if type(period_start) is not date or type(period_end) is not date or period_start > period_end:
            raise PlanningError("Goal period must be a valid inclusive calendar-date range.")
        if not isinstance(account_ids, (tuple, list, set, frozenset)) or any(
                not isinstance(account_id, str) or not account_id.strip() for account_id in account_ids):
            raise PlanningError("Goal account IDs must be nonempty strings.")
        accounts = tuple(sorted({account_id.strip() for account_id in account_ids}))
        if metric_key == "cash_balance" and not accounts:
            raise PlanningError("Cash-balance goals require at least one bank asset account.")
        if metric_key == "roi" and not accounts:
            raise PlanningError("ROI goals require selected invested-capital accounts.")
        if metric_key == "net_profit" and accounts:
            raise PlanningError("Net-profit goals do not accept account filters.")
        amount = _signed_money(target, "Goal target")
        if metric_key == "cash_balance" and amount < 0:
            raise PlanningError("A minimum cash-balance target cannot be negative.")
        key = goal_id.strip()
        if key in self._goal_versions:
            raise PlanningError("Goal ID already exists.")
        goal = FinancialGoal(key, name.strip(), metric_key, _format(amount),
                             "percent" if metric_key == "roi" else "currency",
                             period_start, period_end, accounts, 1)
        self._goal_versions[key] = [goal]
        try:
            self._persist()
        except Exception:
            self._goal_versions.pop(key, None)
            raise
        return goal

    def revise_goal(self, goal_id, *, target, name=None):
        if not isinstance(goal_id, str) or not goal_id.strip():
            raise PlanningError("Goal ID is required.")
        key = goal_id.strip()
        versions = self._goal_versions.get(key)
        if not versions:
            raise PlanningError("Goal was not found.")
        prior = versions[-1]
        amount = _signed_money(target, "Goal target")
        if prior.metric == "cash_balance" and amount < 0:
            raise PlanningError("A minimum cash-balance target cannot be negative.")
        if name is not None and (not isinstance(name, str) or not name.strip()):
            raise PlanningError("Goal name must be nonempty when supplied.")
        revised = FinancialGoal(prior.goal_id, name.strip() if name is not None else prior.name,
                                prior.metric, _format(amount), prior.unit, prior.period_start,
                                prior.period_end, prior.account_ids, prior.revision + 1)
        versions.append(revised)
        try:
            self._persist()
        except Exception:
            versions.pop()
            raise
        return revised

    @property
    def goals(self):
        return tuple(versions[-1] for _, versions in sorted(self._goal_versions.items()))

    @property
    def goal_history(self):
        return tuple(goal for versions in self._goal_versions.values() for goal in versions)

    @property
    def goal_forecasts(self):
        return tuple(self._goal_forecasts[key] for key in sorted(self._goal_forecasts))

    @property
    def planning_forecasts(self):
        return tuple(self._planning_forecasts[key] for key in sorted(self._planning_forecasts))

    def record_goal_forecast(self, forecast_id, goal_id, report, *, as_of,
                             projected_amount, source_ids, account_balances=()):
        if any(not isinstance(value, str) or not value.strip()
               for value in (forecast_id, goal_id)):
            raise PlanningError("Forecast and goal IDs are required.")
        if forecast_id.strip() in self._goal_forecasts:
            raise PlanningError("Forecast ID already exists.")
        if not isinstance(report, ReportSnapshot):
            raise PlanningError("A source-backed report snapshot is required.")
        if type(as_of) is not date or report.period_start is None or report.period_end is None:
            raise PlanningError("Forecast requires a dated report and as-of date.")
        goal_versions = self._goal_versions.get(goal_id.strip())
        if not goal_versions:
            raise PlanningError("Goal was not found.")
        goal = goal_versions[-1]
        if (report.period_start != goal.period_start or report.period_end != as_of or
                not goal.period_start <= as_of <= goal.period_end):
            raise PlanningError("Forecast report must cover the goal start through its as-of date.")
        projected = _signed_money(projected_amount, "Forecast amount")
        if goal.metric == "cash_balance" and projected < 0:
            raise PlanningError("A minimum cash-balance forecast cannot be negative.")
        if not isinstance(source_ids, (tuple, list, set, frozenset)) or not source_ids or any(
                not isinstance(source, str) or not source.strip() for source in source_ids):
            raise PlanningError("Forecast requires nonempty source IDs.")
        forecast_sources = tuple(sorted({source.strip() for source in source_ids}))
        if len(forecast_sources) != len(source_ids):
            raise PlanningError("Forecast source IDs must be unique.")
        if not isinstance(account_balances, (tuple, list)) or any(
                not isinstance(item, AccountBalanceObservation) for item in account_balances):
            raise PlanningError("Forecast actuals require dated account balance observations.")
        balances = tuple(account_balances)
        if goal.metric in {"cash_balance", "roi"}:
            if ({item.account_id for item in balances} != set(goal.account_ids) or
                    len(balances) != len(goal.account_ids) or
                    any(item.as_of != as_of for item in balances)):
                raise PlanningError("Forecast requires one balance observation per goal account as of the report date.")
        elif balances:
            raise PlanningError("Balance observations apply only to cash and ROI goals.")
        profit_sources = {row["source_id"] for row in report.general_ledger
                          if row["account_type"] in {"INCOME", "EXPENSE"}}
        actual_sources = profit_sources | {item.source_id for item in balances}
        if goal.metric == "cash_balance":
            actual_sources = {item.source_id for item in balances}
        if not actual_sources or set(forecast_sources) & actual_sources:
            raise PlanningError("Forecast sources must be distinct from nonempty actual sources.")
        forecast = GoalForecast(forecast_id.strip(), goal.goal_id, goal.revision, as_of,
                                _format(projected), report.basis, report.generation, report.book_hash,
                                report.period_start, report.period_end,
                                tuple(sorted(actual_sources)), forecast_sources)
        self._goal_forecasts[forecast.forecast_id] = forecast
        try:
            self._persist()
        except Exception:
            self._goal_forecasts.pop(forecast.forecast_id, None)
            raise
        return forecast

    def evaluate_goal(self, goal_id, report, *, account_balances=(), forecast_id=None):
        if not isinstance(goal_id, str) or not goal_id.strip():
            raise PlanningError("Goal ID is required.")
        if not isinstance(report, ReportSnapshot):
            raise PlanningError("A source-backed report snapshot is required.")
        versions = self._goal_versions.get(goal_id.strip())
        if not versions:
            raise PlanningError("Goal was not found.")
        goal = versions[-1]
        if (report.period_start != goal.period_start or report.period_end is None or
                report.period_end > goal.period_end):
            raise PlanningError("Report snapshot must cover the goal start through an in-period date.")
        if not isinstance(account_balances, (tuple, list)) or any(
                not isinstance(item, AccountBalanceObservation) for item in account_balances):
            raise PlanningError("Cash goals require dated source-backed account balance observations.")
        balances = tuple(account_balances)
        if goal.metric in {"cash_balance", "roi"}:
            observed_accounts = [item.account_id for item in balances]
            observed_sources = [item.source_id for item in balances]
            if len(set(observed_accounts)) != len(observed_accounts) or len(set(observed_sources)) != len(observed_sources):
                raise PlanningError("Balance observations must have unique account and source IDs.")
            if set(observed_accounts) != set(goal.account_ids):
                raise PlanningError("Goal requires exactly one balance observation for every selected account.")
            if any(item.as_of != report.period_end for item in balances):
                raise PlanningError("Balance observations must match the report period end.")
        elif balances:
            raise PlanningError("Account balance observations apply only to cash and ROI goals.")
        if forecast_id is not None:
            if not isinstance(forecast_id, str) or forecast_id.strip() not in self._goal_forecasts:
                raise PlanningError("Goal forecast was not found.")
            forecast = self._goal_forecasts[forecast_id.strip()]
            if (forecast.goal_id != goal.goal_id or forecast.goal_revision != goal.revision or
                    forecast.as_of != report.period_end or forecast.basis != report.basis or
                    forecast.generation != report.generation or forecast.book_hash != report.book_hash or
                    forecast.report_period_start != report.period_start or
                    forecast.report_period_end != report.period_end):
                raise PlanningError("Goal forecast does not match the active goal and report snapshot.")
        else:
            forecast = None
        cache_key = (goal.goal_id, goal.revision, report.generation, report.book_hash,
                     report.basis, report.period_start, report.period_end,
                     tuple(sorted((item.account_id, item.amount, item.as_of, item.source_id)
                                  for item in balances)), forecast.forecast_id if forecast else None)
        cached = self._goal_evaluations.get(cache_key)
        if cached is not None:
            return cached

        profit_rows = [row for row in report.general_ledger
                       if row["account_type"] in {"INCOME", "EXPENSE"}]
        net_profit = -sum((Decimal(row["amount"]) for row in profit_rows), Decimal("0"))
        source_rows = list(profit_rows)
        if goal.metric == "net_profit":
            actual = net_profit
        elif goal.metric == "cash_balance":
            actual = sum((Decimal(item.amount) for item in balances), Decimal("0"))
            source_ids = tuple(sorted(item.source_id for item in balances))
        else:
            investment = sum((abs(Decimal(item.amount)) for item in balances), Decimal("0"))
            if investment == 0:
                raise PlanningError("ROI cannot be calculated with zero invested capital.")
            actual = (net_profit / investment * Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            source_ids = tuple(sorted({row["source_id"] for row in profit_rows} |
                                      {item.source_id for item in balances}))

        target = Decimal(goal.target)
        progress = ((actual / target * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    if target > 0 else None)
        if goal.metric == "net_profit":
            source_ids = tuple(sorted({row["source_id"] for row in source_rows}))
        if forecast is not None:
            if set(forecast.actual_source_ids) != set(source_ids):
                raise PlanningError("Forecast actual source IDs do not match the supplied report and balances.")
            projected = Decimal(forecast.projected_amount)
            projected_progress = ((projected / target * Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP) if target > 0 else None)
        else:
            projected = None
            projected_progress = None
        result = _freeze({
            "goal_id": goal.goal_id, "goal_revision": goal.revision, "name": goal.name,
            "metric": goal.metric, "unit": goal.unit, "target": goal.target,
            "actual": _format(actual), "variance": _format(actual - target),
            "gap_to_target": _format(max(target - actual, Decimal("0"))),
            "progress_percent": _format(progress) if progress is not None else None,
            "target_met": actual >= target, "period_start": goal.period_start.isoformat(),
            "period_end": goal.period_end.isoformat(), "basis": report.basis,
            "generation": report.generation, "book_hash": report.book_hash,
            "source_ids": source_ids,
            "as_of": report.period_end.isoformat(),
            "forecast_id": forecast.forecast_id if forecast is not None else None,
            "projected": _format(projected) if projected is not None else None,
            "projected_variance": _format(projected - target) if projected is not None else None,
            "projected_gap_to_target": _format(max(target - projected, Decimal("0")))
            if projected is not None else None,
            "projected_progress_percent": _format(projected_progress)
            if projected_progress is not None else None,
            "projected_target_met": projected >= target if projected is not None else None,
            "forecast_source_ids": forecast.source_ids if forecast is not None else (),
        })
        self._goal_evaluations[cache_key] = result
        return result

    def goal_portfolio_report(self, evaluations):
        """Evaluate all active goals together from explicit report and balance inputs."""
        if not isinstance(evaluations, dict):
            raise PlanningError("Goal evaluations must map goal IDs to report inputs.")
        active_ids = {goal.goal_id for goal in self.goals}
        if set(evaluations) != active_ids:
            raise PlanningError("Portfolio report requires exactly one input for every active goal.")
        results = {}
        source_ids = set()
        for goal_id in sorted(active_ids):
            inputs = evaluations[goal_id]
            if not isinstance(inputs, dict) or set(inputs) - {"report", "account_balances", "forecast_id"}:
                raise PlanningError("Goal report inputs have unsupported fields.")
            if "report" not in inputs:
                raise PlanningError("Each goal requires a report snapshot.")
            result = self.evaluate_goal(
                goal_id, inputs["report"],
                account_balances=inputs.get("account_balances", ()),
                forecast_id=inputs.get("forecast_id"))
            overlap = source_ids & set(result["source_ids"])
            if overlap:
                raise PlanningError("Portfolio goal actual sources must be unique across goals.")
            source_ids.update(result["source_ids"])
            forecast_overlap = source_ids & set(result["forecast_source_ids"])
            if forecast_overlap:
                raise PlanningError("Portfolio forecast sources cannot be reused as actual sources.")
            source_ids.update(result["forecast_source_ids"])
            results[goal_id] = result
        return _freeze({"book_id": self._book_id, "goals": results,
                        "source_ids": tuple(sorted(source_ids)),
                        "goal_count": len(results)})

    def goal_dashboard(self, portfolio):
        """Order a goal portfolio for review: goals at risk first, then those
        without a forecast, on track and met. The digest identifies exactly
        what a reviewer saw."""
        if not isinstance(portfolio, MappingProxyType) or portfolio.get("book_id") != self._book_id:
            raise PlanningError("A goal portfolio report from this planning book is required.")
        active = {goal.goal_id: goal.revision for goal in self.goals}
        goals = portfolio.get("goals", {})
        if set(goals) != set(active):
            raise PlanningError("The portfolio no longer covers every active goal.")
        rows = []
        for goal_id, result in goals.items():
            if result["goal_revision"] != active[goal_id]:
                raise PlanningError("The portfolio was built for an earlier version of a goal.")
            # A forecast that misses the target outranks a target met today.
            if result["projected_target_met"] is False:
                status = "at_risk"
            elif result["target_met"]:
                status = "met"
            elif result["projected_target_met"] is None:
                status = "no_forecast"
            else:
                status = "on_track"
            rows.append({"goal_id": goal_id, "name": result["name"], "metric": result["metric"],
                         "unit": result["unit"], "status": status, "target": result["target"],
                         "actual": result["actual"], "gap_to_target": result["gap_to_target"],
                         "progress_percent": result["progress_percent"],
                         "projected": result["projected"],
                         "projected_gap_to_target": result["projected_gap_to_target"],
                         "as_of": result["as_of"], "basis": result["basis"],
                         "goal_revision": result["goal_revision"],
                         "source_ids": list(result["source_ids"]),
                         "forecast_source_ids": list(result["forecast_source_ids"])})
        rows.sort(key=lambda row: (_GOAL_STATUS_ORDER[row["status"]], row["goal_id"]))
        counts = {status: sum(1 for row in rows if row["status"] == status)
                  for status in _GOAL_STATUS_ORDER}
        as_of = max(row["as_of"] for row in rows) if rows else None
        body = {"book_id": self._book_id, "as_of": as_of, "rows": rows, "counts": counts}
        return _freeze({**body, "digest": _digest(body)})

    @property
    def goal_reviews(self):
        return tuple(self._goal_reviews[key] for key in sorted(self._goal_reviews))

    def record_goal_review(self, review_id, dashboard, *, reviewed_by, reviewed_on, decision,
                           note=None):
        """Keep a reviewer's sign-off on exactly the dashboard they saw."""
        if not isinstance(review_id, str) or not review_id.strip():
            raise PlanningError("Goal review ID is required.")
        key = review_id.strip()
        if key in self._goal_reviews:
            raise PlanningError("Goal review ID already exists.")
        if not isinstance(reviewed_by, str) or not reviewed_by.strip():
            raise PlanningError("The reviewer is required.")
        if type(reviewed_on) is not date:
            raise PlanningError("The review date must be a calendar date.")
        if decision not in {"approved", "changes_requested"}:
            raise PlanningError("A goal review is approved or asks for changes.")
        if note is not None and (not isinstance(note, str) or not note.strip()):
            raise PlanningError("A review note must have words in it.")
        if decision == "changes_requested" and note is None:
            raise PlanningError("Say what needs to change when asking for changes.")
        if not isinstance(dashboard, MappingProxyType) or set(dashboard) != {
                "book_id", "as_of", "rows", "counts", "digest"}:
            raise PlanningError("A goal dashboard is required.")
        body = {name: dashboard[name] for name in ("book_id", "as_of", "rows", "counts")}
        if _digest(body) != dashboard["digest"] or dashboard["book_id"] != self._book_id:
            raise PlanningError("The dashboard was changed after it was built.")
        active = {goal.goal_id: goal.revision for goal in self.goals}
        revisions = tuple(sorted((row["goal_id"], row["goal_revision"]) for row in dashboard["rows"]))
        if dict(revisions) != active:
            raise PlanningError("A goal changed after the dashboard was built; build it again.")
        if dashboard["as_of"] is None:
            raise PlanningError("There are no goals to review.")
        as_of = date.fromisoformat(dashboard["as_of"])
        if reviewed_on < as_of:
            raise PlanningError("A review cannot be dated before the figures it reviews.")
        if any(item.dashboard_digest == dashboard["digest"] and
               item.reviewed_by.casefold() == reviewed_by.strip().casefold()
               for item in self._goal_reviews.values()):
            raise PlanningError("This reviewer already reviewed this dashboard.")
        review = GoalReview(key, dashboard["digest"], revisions, as_of, reviewed_by.strip(),
                            reviewed_on, decision, note.strip() if note else None)
        self._goal_reviews[key] = review
        try:
            self._persist()
        except Exception:
            self._goal_reviews.pop(key, None)
            raise
        return review

    def goal_review_status(self, dashboard):
        """Where review of this exact dashboard stands. Any reviewer asking for
        changes outranks approvals; a dashboard built for goals that have since
        changed is stale whatever its reviews say."""
        if not isinstance(dashboard, MappingProxyType) or set(dashboard) != {
                "book_id", "as_of", "rows", "counts", "digest"}:
            raise PlanningError("A goal dashboard is required.")
        body = {name: dashboard[name] for name in ("book_id", "as_of", "rows", "counts")}
        if _digest(body) != dashboard["digest"] or dashboard["book_id"] != self._book_id:
            raise PlanningError("The dashboard was changed after it was built.")
        reviews = sorted((item for item in self._goal_reviews.values()
                          if item.dashboard_digest == dashboard["digest"]),
                         key=lambda item: (item.reviewed_on, item.review_id))
        decisions = [{"review_id": item.review_id, "reviewed_by": item.reviewed_by,
                      "reviewed_on": item.reviewed_on.isoformat(), "decision": item.decision,
                      "note": item.note} for item in reviews]
        active = {goal.goal_id: goal.revision for goal in self.goals}
        shown = {row["goal_id"]: row["goal_revision"] for row in dashboard["rows"]}
        if shown != active:
            status = "stale"
        elif not reviews:
            status = "unreviewed"
        elif any(item.decision == "changes_requested" for item in reviews):
            status = "changes_requested"
        else:
            status = "approved"
        return _freeze({"status": status, "reviews": decisions})

    def benchmark_review_report(self, *, as_of, max_age_days=365, metric=None):
        """Reviewer-facing table of benchmark reviews with their sources, dates,
        units, comparability decisions and warnings, plus a CSV copy."""
        if type(as_of) is not date:
            raise PlanningError("The report date must be a calendar date.")
        if type(max_age_days) is not int or max_age_days < 0:
            raise PlanningError("The benchmark age limit must be a whole number of days.")
        if metric is not None and (not isinstance(metric, str) or not metric.strip()):
            raise PlanningError("Benchmark metric filter is invalid.")
        rows = []
        for review in sorted(self._benchmark_reviews.values(),
                             key=lambda item: (item.metric, item.reviewed_on, item.review_id)):
            if review.reviewed_on > as_of or (metric is not None and review.metric != metric.strip()):
                continue
            age = (review.actual_observed_on - review.benchmark_observed_on).days
            warnings = []
            if age < 0:
                warnings.append(f"The benchmark is dated {-age} days after the actual figure.")
            elif age > max_age_days:
                warnings.append(f"The benchmark is {age} days older than the actual figure.")
            if not review.comparable:
                position = "not compared"
            else:
                variance = Decimal(review.variance)
                position = "above" if variance > 0 else "below" if variance < 0 else "equal"
            rows.append({
                "review_id": review.review_id, "metric": review.metric, "unit": review.unit,
                "benchmark_value": review.benchmark_value,
                "benchmark_source": review.benchmark_source,
                "benchmark_observed_on": review.benchmark_observed_on.isoformat(),
                "benchmark_age_days": age, "actual_value": review.actual_value,
                "actual_observed_on": review.actual_observed_on.isoformat(),
                "actual_source_ids": list(review.actual_source_ids),
                "report_basis": review.report_basis,
                "report_generation": review.report_generation,
                "report_book_hash": review.report_book_hash,
                "comparable": review.comparable,
                "comparability_assessment": review.comparability_assessment,
                "variance": review.variance, "variance_percent": review.variance_percent,
                "position": position, "reviewed_by": review.reviewed_by,
                "reviewed_on": review.reviewed_on.isoformat(), "warnings": warnings})
        columns = ("review_id", "metric", "unit", "benchmark_value", "benchmark_source", "benchmark_observed_on",
                   "benchmark_age_days", "actual_value", "actual_observed_on", "actual_source_ids",
                   "report_basis", "report_generation", "report_book_hash",
                   "comparable", "comparability_assessment", "variance", "variance_percent",
                   "position", "reviewed_by", "reviewed_on", "warnings")
        import csv
        import io
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            cells = []
            for column in columns:
                value = row[column]
                if isinstance(value, list):
                    value = "; ".join(str(item) for item in value)
                elif isinstance(value, bool):
                    value = "yes" if value else "no"
                elif value is None:
                    value = ""
                text = str(value)
                # Keep spreadsheet programs from running a cell as a formula.
                if (text[:1] in {"\t", "\r"} or
                        (text.lstrip()[:1] in {"=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20"}
                         and not re.fullmatch(r"-?\d+(\.\d+)?", text))):
                    text = "'" + text
                cells.append(text)
            writer.writerow(cells)
        content = buffer.getvalue()
        summary = {"reviews": len(rows),
                   "comparable": sum(1 for row in rows if row["comparable"]),
                   "not_comparable": sum(1 for row in rows if not row["comparable"]),
                   "with_warnings": sum(1 for row in rows if row["warnings"])}
        return _freeze({"book_id": self._book_id, "as_of": as_of.isoformat(),
                        "max_age_days": max_age_days, "columns": list(columns), "rows": rows,
                        "summary": summary, "csv": content,
                        "csv_sha256": sha256(content.encode("utf-8")).hexdigest()})

    def benchmarks(self, *, metric=None):
        if metric is not None and (not isinstance(metric, str) or not metric.strip()):
            raise PlanningError("Benchmark metric filter is invalid.")
        records = (item for item in self._benchmarks.values()
                   if metric is None or item.metric == metric.strip())
        return tuple(sorted(records, key=lambda item: (item.metric, item.observed_on, item.benchmark_id)))

    @property
    def benchmark_reviews(self):
        return tuple(self._benchmark_reviews[key] for key in sorted(self._benchmark_reviews))

    def review_benchmark(self, review_id, benchmark_id, *, actual_value, actual_source_id,
                         actual_observed_on, unit, reviewed_by, reviewed_on,
                         comparable, comparability_assessment):
        values = (review_id, benchmark_id, actual_source_id, unit, reviewed_by,
                  comparability_assessment)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise PlanningError("Benchmark review identity, source, unit, reviewer and comparability assessment are required.")
        key = review_id.strip()
        if key in self._benchmark_reviews:
            raise PlanningError("Benchmark review ID already exists.")
        benchmark = self._benchmarks.get(benchmark_id.strip())
        if benchmark is None:
            raise PlanningError("Benchmark was not found.")
        source = actual_source_id.strip()
        if source not in self._sources:
            raise PlanningError("Benchmark actual source must exist in this planning book.")
        unit_key = unit.strip()
        if unit_key != benchmark.unit:
            raise PlanningError("Benchmark and actual units must match exactly.")
        if type(actual_observed_on) is not date or type(reviewed_on) is not date:
            raise PlanningError("Benchmark review dates must be calendar dates.")
        if type(comparable) is not bool:
            raise PlanningError("Benchmark comparability decision must be explicit.")
        actual = _money(actual_value, "Benchmark actual")
        expected = Decimal(benchmark.value)
        variance = actual - expected if comparable else None
        percentage = ((variance / expected * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
                      if variance is not None and expected else None)
        review = BenchmarkReview(
            key, benchmark.benchmark_id, benchmark.metric, benchmark.value, benchmark.source,
            benchmark.observed_on, _format(actual), (source,), actual_observed_on, unit_key,
            reviewed_by.strip(), reviewed_on, comparable, comparability_assessment.strip(),
            _format(variance) if variance is not None else None,
            _format(percentage) if percentage is not None and comparable else None)
        self._benchmark_reviews[key] = review
        try:
            self._persist()
        except Exception:
            self._benchmark_reviews.pop(key, None)
            raise
        return review

    def review_benchmark_from_report(self, review_id, benchmark_id, report, *,
                                     reviewed_by, reviewed_on, comparable,
                                     comparability_assessment, cogs_account_ids=()):
        """Derive supported benchmark actuals from exact report ledger rows."""
        if not isinstance(report, ReportSnapshot):
            raise PlanningError("Benchmark comparison requires a report snapshot.")
        if (report.period_start is None or report.period_end is None or
                type(reviewed_on) is not date):
            raise PlanningError("Benchmark comparison requires a dated report and review date.")
        if not isinstance(reviewed_by, str) or not reviewed_by.strip() or not isinstance(
                comparability_assessment, str) or not comparability_assessment.strip():
            raise PlanningError("Benchmark reviewer and comparability assessment are required.")
        if type(comparable) is not bool:
            raise PlanningError("Benchmark comparability decision must be explicit.")
        key = benchmark_id.strip() if isinstance(benchmark_id, str) else ""
        benchmark = self._benchmarks.get(key)
        if benchmark is None:
            raise PlanningError("Benchmark was not found.")
        metric = benchmark.metric.casefold().replace("-", "_").replace(" ", "_")
        ledger_rows = tuple(report.general_ledger)
        if metric == "net_profit":
            selected = [row for row in ledger_rows
                        if row["account_type"] in {"INCOME", "EXPENSE"}]
            actual = -sum((Decimal(row["amount"]) for row in selected), Decimal("0"))
            expected_unit = "currency"
        elif metric == "revenue":
            selected = [row for row in ledger_rows if row["account_type"] == "INCOME"]
            actual = -sum((Decimal(row["amount"]) for row in selected), Decimal("0"))
            expected_unit = "currency"
        elif metric == "expenses":
            selected = [row for row in ledger_rows if row["account_type"] == "EXPENSE"]
            actual = sum((Decimal(row["amount"]) for row in selected), Decimal("0"))
            expected_unit = "currency"
        elif metric in {"gross_margin", "gross_margin_percent"}:
            if not isinstance(cogs_account_ids, (tuple, list, set, frozenset)) or not cogs_account_ids or any(
                    not isinstance(account, str) or not account.strip() for account in cogs_account_ids):
                raise PlanningError("Gross-margin comparison requires selected cost-of-goods accounts.")
            cogs_accounts = {account.strip() for account in cogs_account_ids}
            revenue_rows = [row for row in ledger_rows if row["account_type"] == "INCOME"]
            cogs_rows = [row for row in ledger_rows
                         if row["account_type"] == "EXPENSE" and row["account_id"] in cogs_accounts]
            if ({row["account_id"] for row in cogs_rows} != cogs_accounts or not revenue_rows):
                raise PlanningError("Gross-margin report must contain revenue and every selected cost account.")
            revenue = -sum((Decimal(row["amount"]) for row in revenue_rows), Decimal("0"))
            cogs = sum((Decimal(row["amount"]) for row in cogs_rows), Decimal("0"))
            if revenue <= 0:
                raise PlanningError("Gross margin requires positive report revenue.")
            actual = ((revenue - cogs) / revenue * Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            selected = revenue_rows + cogs_rows
            expected_unit = "%"
        else:
            raise PlanningError("Benchmark metric cannot be derived from a report snapshot.")
        if benchmark.unit != expected_unit:
            raise PlanningError("Benchmark unit does not match its report metric.")
        if not selected:
            raise PlanningError("Benchmark report contains no source rows for its metric.")
        source_ids = tuple(sorted({row["source_id"] for row in selected}))
        if len(source_ids) != len(selected):
            raise PlanningError("Benchmark metric source rows must have unique source IDs.")
        variance = actual - Decimal(benchmark.value) if comparable else None
        percentage = ((variance / Decimal(benchmark.value) * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
                      if variance is not None and Decimal(benchmark.value) else None)
        review = BenchmarkReview(
            review_id.strip() if isinstance(review_id, str) else "", benchmark.benchmark_id,
            benchmark.metric, benchmark.value, benchmark.source, benchmark.observed_on,
            _format(actual), source_ids, report.period_end, benchmark.unit, reviewed_by.strip(),
            reviewed_on, comparable, comparability_assessment.strip(),
            _format(variance) if variance is not None else None,
            _format(percentage) if percentage is not None else None,
            report.basis, report.generation, report.book_hash,
            tuple(sorted(cogs_accounts)) if metric in {"gross_margin", "gross_margin_percent"} else ())
        if not review.review_id or review.review_id in self._benchmark_reviews:
            raise PlanningError("Benchmark review ID is missing or already exists.")
        self._benchmark_reviews[review.review_id] = review
        try:
            self._persist()
        except Exception:
            self._benchmark_reviews.pop(review.review_id, None)
            raise
        return review

    def _in_period(self, period_start, period_end):
        return (entry for entry in self._entries.values()
                if period_start <= entry.occurred_on <= period_end)

    @staticmethod
    def _validate_period(period_start, period_end):
        if not isinstance(period_start, date) or not isinstance(period_end, date) or period_start > period_end:
            raise PlanningError("Planning period is invalid.")
