"""Versioned budget records and exact actual-versus-budget comparisons."""
from dataclasses import dataclass
from contextlib import closing
from decimal import Decimal, InvalidOperation
from datetime import date
from hashlib import sha256
import json
import sqlite3
from types import MappingProxyType


class BudgetError(ValueError):
    pass


class SQLiteBudgetStore:
    """Integrity-checked SQLite snapshots for company budget versions."""

    def __init__(self, path):
        self.path = str(path)
        try:
            with closing(sqlite3.connect(self.path)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS budget_state ("
                        "book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
        except sqlite3.Error as error:
            raise BudgetError("Budget storage could not be initialized.") from error

    @staticmethod
    def _canonical(payload):
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def load(self, book_id):
        try:
            with closing(sqlite3.connect(self.path)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM budget_state WHERE book_id=?",
                    (book_id,)).fetchone()
            if row is None:
                return None
            revision, digest, encoded = row
            payload = json.loads(encoded)
            if (type(revision) is not int or revision < 1 or
                    sha256(self._canonical(payload).encode("utf-8")).hexdigest() != digest):
                raise BudgetError("Budget snapshot failed its integrity check.")
            return revision, payload
        except BudgetError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise BudgetError("Budget snapshot could not be read.") from error

    def save(self, book_id, expected_revision, payload):
        encoded = self._canonical(payload)
        digest = sha256(encoded.encode("utf-8")).hexdigest()
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT revision FROM budget_state WHERE book_id=?", (book_id,)).fetchone()
                current = row[0] if row else 0
                if current != expected_revision:
                    raise BudgetError("Budget book changed; reload before saving.")
                revision = current + 1
                connection.execute(
                    "INSERT INTO budget_state(book_id,revision,payload_hash,payload) VALUES(?,?,?,?) "
                    "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision, "
                    "payload_hash=excluded.payload_hash,payload=excluded.payload",
                    (book_id, revision, digest, encoded))
                connection.commit()
            return revision
        except BudgetError:
            raise
        except sqlite3.Error as error:
            raise BudgetError("Budget snapshot could not be saved.") from error


def _money(value, label):
    if not isinstance(value, str):
        raise BudgetError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise BudgetError(f"{label} is invalid.") from error
    if not amount.is_finite():
        raise BudgetError(f"{label} must be finite.")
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
class BudgetVersion:
    budget_id: str
    version: int
    period_start: date
    period_end: date
    amounts: dict
    source_id: str

    def __post_init__(self):
        if not isinstance(self.amounts, dict) and not isinstance(self.amounts, MappingProxyType):
            raise BudgetError("Budget amounts must be an account mapping.")
        object.__setattr__(self, "amounts", MappingProxyType(dict(self.amounts)))


class BudgetBook:
    def __init__(self, *, store=None, book_id="default", create=False):
        if store is not None and not isinstance(store, SQLiteBudgetStore):
            raise BudgetError("Budget storage must use SQLiteBudgetStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise BudgetError("Budget book identity is required.")
        self._store = store
        self._book_id = book_id.strip()
        self._revision = 0
        self._batching = False
        self._versions = {}
        self._sources = set()
        if store is not None:
            saved = store.load(self._book_id)
            if saved is None:
                if create is not True:
                    raise BudgetError("Durable budget book was not found.")
                self._revision = store.save(self._book_id, 0, self._payload())
            else:
                self._revision, payload = saved
                self._restore(payload)

    @property
    def revision(self):
        return self._revision

    def _payload(self):
        return {"versions": [{"budget_id": row.budget_id, "version": row.version,
                              "period_start": row.period_start.isoformat(),
                              "period_end": row.period_end.isoformat(),
                              "amounts": dict(row.amounts), "source_id": row.source_id}
                             for key in sorted(self._versions)
                             for row in self._versions[key]]}

    def _restore(self, payload):
        try:
            if not isinstance(payload, dict) or set(payload) != {"versions"}:
                raise ValueError
            for row in payload["versions"]:
                record = BudgetVersion(row["budget_id"], row["version"],
                                       date.fromisoformat(row["period_start"]),
                                       date.fromisoformat(row["period_end"]),
                                       row["amounts"], row["source_id"])
                history = self._versions.get(record.budget_id, [])
                if (not isinstance(record.budget_id, str) or not record.budget_id.strip() or
                        type(record.version) is not int or record.version != len(history) + 1 or
                        type(record.period_start) is not date or type(record.period_end) is not date or
                        record.period_start > record.period_end or
                        not isinstance(record.source_id, str) or not record.source_id.strip() or
                        record.source_id in self._sources or not record.amounts):
                    raise ValueError
                amounts = {}
                for account, amount in record.amounts.items():
                    if not isinstance(account, str) or not account.strip() or account.strip() in amounts:
                        raise ValueError
                    amounts[account.strip()] = _format(_money(amount, "Budget amount"))
                record = BudgetVersion(record.budget_id.strip(), record.version,
                                       record.period_start, record.period_end,
                                       MappingProxyType(amounts), record.source_id.strip())
                self._versions.setdefault(record.budget_id, []).append(record)
                self._sources.add(record.source_id)
        except (KeyError, TypeError, ValueError) as error:
            raise BudgetError("Durable budget snapshot is malformed.") from error

    def _persist(self):
        if self._store is not None and not self._batching:
            self._revision = self._store.save(self._book_id, self._revision, self._payload())

    @staticmethod
    def _budget_key(budget_id):
        if not isinstance(budget_id, str) or not budget_id.strip():
            raise BudgetError("Budget ID is required.")
        return budget_id.strip()

    @property
    def budgets(self):
        return tuple(self._versions[key][-1] for key in sorted(self._versions))

    def save(self, budget_id, period_start, period_end, amounts, source_id):
        if not isinstance(budget_id, str) or not budget_id.strip() or not isinstance(source_id, str) or not source_id.strip():
            raise BudgetError("Budget and source IDs are required.")
        if not isinstance(period_start, date) or not isinstance(period_end, date) or period_start > period_end:
            raise BudgetError("Budget period is invalid.")
        if not isinstance(amounts, dict) or not amounts or any(not isinstance(account, str) or not account.strip() for account in amounts):
            raise BudgetError("Budget amounts must be a nonempty account mapping.")
        normalized = {}
        for account, value in amounts.items():
            key = account.strip()
            if key in normalized:
                raise BudgetError("Budget account IDs collide after normalization.")
            normalized[key] = _format(_money(value, "Budget amount"))
        source = source_id.strip()
        if source in self._sources:
            raise BudgetError("Budget source ID was already recorded.")
        prior = self._versions.get(budget_id.strip(), ())
        version = len(prior) + 1
        record = BudgetVersion(budget_id.strip(), version, period_start, period_end,
                               MappingProxyType(normalized), source)
        self._versions.setdefault(record.budget_id, []).append(record)
        self._sources.add(source)
        try:
            self._persist()
        except Exception:
            self._versions[record.budget_id].pop()
            if not self._versions[record.budget_id]:
                self._versions.pop(record.budget_id)
            self._sources.discard(source)
            raise
        return record

    def save_batch(self, budgets):
        """Save multiple budget versions atomically."""
        if not isinstance(budgets, (tuple, list)) or not budgets:
            raise BudgetError("A nonempty budget batch is required.")
        allowed = {"budget_id", "period_start", "period_end", "amounts", "source_id"}
        original_versions = {key: list(value) for key, value in self._versions.items()}
        original_sources = set(self._sources)
        original_revision = self._revision
        try:
            self._batching = True
            saved = []
            for values in budgets:
                if not isinstance(values, dict) or set(values) != allowed:
                    raise BudgetError("Budget batch fields are invalid.")
                saved.append(self.save(values["budget_id"], values["period_start"],
                                       values["period_end"], values["amounts"],
                                       values["source_id"]))
            self._batching = False
            self._persist()
        except Exception:
            self._batching = False
            self._versions = original_versions
            self._sources = original_sources
            self._revision = original_revision
            raise
        return tuple(saved)

    def latest(self, budget_id):
        versions = self._versions.get(self._budget_key(budget_id))
        if not versions:
            raise BudgetError("Budget was not found.")
        return versions[-1]

    def versions(self, budget_id):
        key = self._budget_key(budget_id)
        versions = self._versions.get(key)
        if not versions:
            raise BudgetError("Budget was not found.")
        return tuple(versions)

    def compare_versions(self, budget_id, left_version, right_version):
        versions = self.versions(budget_id)
        if type(left_version) is not int or type(right_version) is not int:
            raise BudgetError("Budget versions must be integers.")
        selected = {version.version: version for version in versions}
        if left_version not in selected or right_version not in selected:
            raise BudgetError("Budget version was not found.")
        left, right = selected[left_version], selected[right_version]
        if (left.period_start, left.period_end) != (right.period_start, right.period_end):
            raise BudgetError("Budget versions have different periods.")
        accounts = sorted(set(left.amounts) | set(right.amounts))
        return _freeze({"budget_id": left.budget_id, "left_version": left.version,
                "right_version": right.version,
                "accounts": {account: {"left": left.amounts.get(account, "0"),
                                       "right": right.amounts.get(account, "0"),
                                       "change": _format(Decimal(right.amounts.get(account, "0")) -
                                                          Decimal(left.amounts.get(account, "0")))}
                              for account in accounts}})

    def variance(self, budget_id, actuals):
        budget = self.latest(budget_id)
        if not isinstance(actuals, dict):
            raise BudgetError("Actuals must be an account mapping.")
        normalized_actuals = self._actuals(actuals)
        keys = sorted(set(budget.amounts) | set(normalized_actuals))
        result = {}
        for account in keys:
            budgeted = _money(budget.amounts.get(account, "0"), "Budget amount")
            actual = _money(normalized_actuals.get(account, "0"), "Actual amount")
            result[account] = {"budget": _format(budgeted), "actual": _format(actual),
                               "variance": _format(actual - budgeted)}
        return _freeze({"budget_id": budget.budget_id, "version": budget.version,
                "period_start": budget.period_start.isoformat(),
                "period_end": budget.period_end.isoformat(), "source_id": budget.source_id,
                "accounts": result})

    def forecast(self, budget_id, as_of, actuals_to_date):
        budget = self.latest(budget_id)
        if not isinstance(as_of, date) or not budget.period_start <= as_of <= budget.period_end:
            raise BudgetError("Forecast date must be inside the budget period.")
        if not isinstance(actuals_to_date, dict):
            raise BudgetError("Actuals must be an account mapping.")
        normalized_actuals = self._actuals(actuals_to_date)
        elapsed_days = (as_of - budget.period_start).days + 1
        period_days = (budget.period_end - budget.period_start).days + 1
        keys = sorted(set(budget.amounts) | set(normalized_actuals))
        result = {}
        for account in keys:
            budgeted = _money(budget.amounts.get(account, "0"), "Budget amount")
            actual = _money(normalized_actuals.get(account, "0"), "Actual amount")
            projected = actual * Decimal(period_days) / Decimal(elapsed_days)
            result[account] = {"budget": _format(budgeted), "actual_to_date": _format(actual),
                               "projected": _format(projected),
                               "variance": _format(projected - budgeted)}
        return _freeze({"budget_id": budget.budget_id, "version": budget.version,
                "as_of": as_of.isoformat(), "period_start": budget.period_start.isoformat(),
                "period_end": budget.period_end.isoformat(), "source_id": budget.source_id,
                "accounts": result})

    @staticmethod
    def _actuals(actuals):
        normalized = {}
        for account, value in actuals.items():
            if not isinstance(account, str) or not account.strip():
                raise BudgetError("Actual account IDs must be nonempty strings.")
            key = account.strip()
            if key in normalized:
                raise BudgetError("Actual account IDs collide after normalization.")
            normalized[key] = value
        return normalized
