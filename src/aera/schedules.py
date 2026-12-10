"""Exact-decimal prepaid/accrual schedules without ledger side effects."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from datetime import date
from types import MappingProxyType
from contextlib import closing
import hashlib
import json
import sqlite3


class ScheduleError(ValueError):
    pass


def _freeze_schedule(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze_schedule(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_schedule(item) for item in value)
    return value


def _plain_schedule(value):
    if isinstance(value, MappingProxyType):
        return {key: _plain_schedule(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_schedule(item) for item in value]
    return value


class SQLitePrepaidScheduleStore:
    """Integrity-checked snapshots with optimistic revision fencing."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS prepaid_schedule_state ("
                        "schedule_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS prepaid_schedule_revisions ("
                        "schedule_id TEXT NOT NULL, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL, "
                        "PRIMARY KEY(schedule_id, revision))")
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise ScheduleError("Prepaid schedule storage could not be opened.") from error

    def load(self, schedule_id):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM prepaid_schedule_state WHERE schedule_id=?",
                    (schedule_id,)).fetchone()
            if row is None:
                return None
            revision, digest, payload = row
            value = json.loads(payload)
            if _schedule_digest(value) != digest:
                raise ScheduleError("Prepaid schedule snapshot failed its integrity check.")
            return revision, value
        except ScheduleError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise ScheduleError("Prepaid schedule snapshot could not be read.") from error

    def history(self, schedule_id):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                rows = connection.execute(
                    "SELECT revision,payload_hash,payload FROM prepaid_schedule_revisions "
                    "WHERE schedule_id=? ORDER BY revision", (schedule_id,)).fetchall()
            history = []
            for revision, digest, payload in rows:
                value = json.loads(payload)
                if _schedule_digest(value) != digest:
                    raise ScheduleError("Prepaid schedule revision failed its integrity check.")
                history.append((revision, value))
            return tuple(history)
        except ScheduleError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise ScheduleError("Prepaid schedule revision history could not be read.") from error

    def save(self, schedule_id, expected_revision, value):
        try:
            payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                                 sort_keys=True, separators=(",", ":"))
            digest = _schedule_digest(value)
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM prepaid_schedule_state WHERE schedule_id=?",
                        (schedule_id,)).fetchone()
                    current = row[0] if row else 0
                    if current != expected_revision:
                        raise ScheduleError("Prepaid schedule changed; reload before saving.")
                    connection.execute(
                        "INSERT INTO prepaid_schedule_state VALUES(?,?,?,?) "
                        "ON CONFLICT(schedule_id) DO UPDATE SET revision=excluded.revision, "
                        "payload_hash=excluded.payload_hash,payload=excluded.payload",
                        (schedule_id, current + 1, digest, payload))
                    connection.execute(
                        "INSERT INTO prepaid_schedule_revisions VALUES(?,?,?,?)",
                        (schedule_id, current + 1, digest, payload))
            return current + 1
        except ScheduleError:
            raise
        except (sqlite3.Error, TypeError, ValueError) as error:
            raise ScheduleError("Prepaid schedule snapshot could not be saved.") from error


def _schedule_digest(value):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _money(value, label):
    if not isinstance(value, str):
        raise ScheduleError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise ScheduleError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount < 0:
        raise ScheduleError(f"{label} must be nonnegative and finite.")
    return amount


@dataclass(frozen=True)
class ScheduleEntry:
    entry_id: str
    entry_date: date
    kind: str
    amount: str
    source_id: str
    reverses_entry_id: str | None = None
    ledger_receipt: object | None = None


class PrepaidSchedule:
    schedule_type = "prepaid"
    normal_balance = "debit"

    def __init__(self, schedule_id, opening_balance=None, *, company_id=None,
                 store=None, create=False):
        if not isinstance(schedule_id, str) or not schedule_id.strip():
            raise ScheduleError("Schedule ID is required.")
        self.schedule_id = schedule_id.strip()
        if company_id is not None and (not isinstance(company_id, str) or not company_id.strip()):
            raise ScheduleError("Schedule company identity is invalid.")
        self.company_id = company_id.strip() if isinstance(company_id, str) else None
        self._opening_balance = _money("0" if opening_balance is None else opening_balance,
                                       "Opening balance")
        self._balance = self._opening_balance
        self._entries = {}
        self._sources = set()
        self._release_runs = set()
        self._release_history = []
        if store is not None and not isinstance(store, SQLitePrepaidScheduleStore):
            raise ScheduleError("Schedule storage must use SQLitePrepaidScheduleStore.")
        if store is not None and self.company_id is None:
            raise ScheduleError("Durable schedules require a company identity.")
        self._storage_id = (f"{len(self.company_id)}:{self.company_id}{self.schedule_id}"
                            if self.company_id is not None else self.schedule_id)
        self._store, self._revision = store, 0
        if store is not None:
            saved = store.load(self._storage_id)
            if saved is None:
                if create is not True:
                    raise ScheduleError("Prepaid schedule was not found.")
                self._revision = store.save(self._storage_id, 0, self._payload())
            else:
                self._revision, payload = saved
                if payload.get("schedule_type") != self.schedule_type:
                    raise ScheduleError("Saved schedule type does not match the requested type.")
                if (opening_balance is not None and
                        payload.get("opening_balance") != format(self._opening_balance, "f")):
                    raise ScheduleError("Opening balance conflicts with the saved schedule.")
                self._opening_balance = _money(payload.get("opening_balance"), "Opening balance")
                self._balance = self._opening_balance
                self._install(payload)

    @property
    def revision(self):
        return self._revision

    @property
    def is_durable(self):
        return self._store is not None

    @property
    def revision_history(self):
        if self._store is None:
            return ()
        return tuple(MappingProxyType({"revision": revision,
                                       "snapshot": _freeze_schedule(payload)})
                     for revision, payload in self._store.history(self._storage_id))

    @property
    def balance(self):
        return format(self._balance, "f")

    @property
    def entries(self):
        return tuple(self._entries[key] for key in sorted(self._entries))

    def entry_by_source(self, source_id):
        if not isinstance(source_id, str) or not source_id.strip():
            raise ScheduleError("Schedule source ID is required.")
        return next((entry for entry in self._entries.values()
                     if entry.source_id == source_id.strip()), None)

    def preview_entry(self, **entry):
        """Validate an entry against a copy without changing or saving this schedule."""
        preview = object.__new__(type(self))
        preview.__dict__ = self.__dict__.copy()
        preview._entries = dict(self._entries)
        preview._sources = set(self._sources)
        preview._release_runs = set(self._release_runs)
        preview._release_history = list(self._release_history)
        return preview._record(**entry)

    @property
    def release_history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._release_history)

    def _record(self, *, entry_id, entry_date, kind, amount, source_id, run_id=None,
                reverses_entry_id=None, ledger_receipt=None):
        if not all(isinstance(value, str) and value.strip() for value in (entry_id, kind, source_id)):
            raise ScheduleError("Entry ID, kind, and source ID are required.")
        kind_key = kind.strip()
        if kind_key not in {"addition", "release", "reversal"} or not isinstance(entry_date, date):
            raise ScheduleError("Schedule entry type or date is invalid.")
        value = _money(amount, "Entry amount")
        entry_key = entry_id.strip()
        if entry_key in self._entries:
            raise ScheduleError("Entry ID already exists.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise ScheduleError("Schedule source ID was already recorded.")
        run_key = run_id.strip() if isinstance(run_id, str) else run_id
        if run_id is not None and (not isinstance(run_id, str) or not run_key):
            raise ScheduleError("Schedule run ID must be a nonempty string.")
        if kind_key == "release" and run_key is not None and run_key in self._release_runs:
            raise ScheduleError("Schedule release run was already recorded.")
        reversal_key = (reverses_entry_id.strip() if isinstance(reverses_entry_id, str)
                        else reverses_entry_id)
        if reverses_entry_id is not None and (not isinstance(reverses_entry_id, str) or not reversal_key):
            raise ScheduleError("Reversal entry ID must be nonempty when supplied.")
        if kind_key == "reversal" and reversal_key is None:
            raise ScheduleError("A reversal must identify the release entry it reverses.")
        if reversal_key is not None:
            original = self._entries.get(reversal_key)
            if kind_key != "reversal" or original is None or original.kind != "release":
                raise ScheduleError("A reversal must identify an existing release entry.")
            if entry_date < original.entry_date:
                raise ScheduleError("A reversal cannot precede the original release date.")
            already_reversed = sum(
                (Decimal(item.amount) for item in self._entries.values()
                 if item.reverses_entry_id == reversal_key), Decimal("0"))
            if already_reversed + value > Decimal(original.amount):
                raise ScheduleError("Reversal cannot exceed the original release amount.")
        receipt = None
        if ledger_receipt is not None:
            required = {"command_id", "generation", "payload_hash", "native_transaction_id",
                        "posted_on", "currency", "splits"}
            if (not isinstance(ledger_receipt, dict) or set(ledger_receipt) != required or
                    not isinstance(ledger_receipt.get("command_id"), str) or
                    not ledger_receipt["command_id"].strip() or
                    type(ledger_receipt.get("generation")) is not int or
                    ledger_receipt["generation"] < 1 or
                    not isinstance(ledger_receipt.get("payload_hash"), str) or
                    len(ledger_receipt["payload_hash"]) != 64 or
                    any(char not in "0123456789abcdef" for char in ledger_receipt["payload_hash"]) or
                    not isinstance(ledger_receipt.get("native_transaction_id"), str) or
                    not ledger_receipt["native_transaction_id"].strip() or
                    ledger_receipt.get("posted_on") != entry_date.isoformat() or
                    not isinstance(ledger_receipt.get("currency"), str) or
                    not ledger_receipt["currency"].strip() or
                    not isinstance(ledger_receipt.get("splits"), (list, tuple)) or
                    len(ledger_receipt["splits"]) < 2):
                raise ScheduleError("Schedule ledger receipt is invalid or does not match its entry.")
            split_total = Decimal("0")
            split_values = []
            for split in ledger_receipt["splits"]:
                if (not isinstance(split, dict) or set(split) != {"account_id", "value", "memo"} or
                        not isinstance(split["account_id"], str) or not split["account_id"].strip() or
                        not isinstance(split["value"], str) or not isinstance(split["memo"], str)):
                    raise ScheduleError("Schedule ledger receipt split is invalid.")
                try:
                    split_value = Decimal(split["value"])
                except InvalidOperation as error:
                    raise ScheduleError("Schedule ledger receipt split is invalid.") from error
                if not split_value.is_finite():
                    raise ScheduleError("Schedule ledger receipt split is non-finite.")
                split_total += split_value
                split_values.append(split_value)
            positive_total = sum((item for item in split_values if item > 0), Decimal("0"))
            negative_total = -sum((item for item in split_values if item < 0), Decimal("0"))
            if split_total != 0 or positive_total != value or negative_total != value:
                raise ScheduleError("Schedule ledger receipt splits do not match the scheduled amount.")
            receipt = _freeze_schedule(ledger_receipt)
        delta = value if kind_key == "addition" or kind_key == "reversal" else -value
        if self._balance + delta < 0:
            raise ScheduleError("Schedule release exceeds available balance.")
        if self._balance_as_of(entry_date) + delta < 0:
            raise ScheduleError("Schedule entry would make its effective-date balance negative.")
        self._balance += delta
        entry = ScheduleEntry(entry_key, entry_date, kind_key, format(value, "f"), source_key,
                              reversal_key, receipt)
        self._entries[entry.entry_id] = entry
        self._sources.add(source_key)
        if kind_key == "release" and run_key is not None:
            self._release_runs.add(run_key)
            self._release_history.append({"run_id": run_key, "entry_id": entry.entry_id,
                                          "entry_date": entry.entry_date,
                                          "amount": entry.amount, "source_id": entry.source_id})
        return entry

    def record(self, **entry):
        previous = self._state()
        recorded = self._record(**entry)
        try:
            self._persist()
        except Exception:
            self._restore(previous)
            raise
        return recorded

    def _state(self):
        return (self._balance, dict(self._entries), set(self._sources),
                set(self._release_runs), list(self._release_history))

    def _restore(self, state):
        (self._balance, self._entries, self._sources,
         self._release_runs, self._release_history) = state

    def _payload(self):
        return {"schedule_id": self.schedule_id, "company_id": self.company_id,
                "schedule_type": self.schedule_type,
                "opening_balance": format(self._opening_balance, "f"),
                "balance": self.balance,
                "entries": [{"entry_id": entry.entry_id,
                             "entry_date": entry.entry_date.isoformat(),
                             "kind": entry.kind, "amount": entry.amount,
                             "source_id": entry.source_id,
                             "run_id": next((row["run_id"] for row in self._release_history
                                             if row["entry_id"] == entry.entry_id), None),
                             "reverses_entry_id": entry.reverses_entry_id,
                             "ledger_receipt": (_plain_schedule(entry.ledger_receipt)
                                                if entry.ledger_receipt is not None else None)}
                            for entry in self._entries.values()]}

    def _persist(self):
        if self._store is not None:
            self._revision = self._store.save(self._storage_id, self._revision, self._payload())

    def _install(self, payload):
        if (not isinstance(payload, dict) or payload.get("schedule_id") != self.schedule_id
                or payload.get("company_id") != self.company_id
                or payload.get("schedule_type") != self.schedule_type
                or not isinstance(payload.get("entries"), list)):
            raise ScheduleError("Saved prepaid schedule has an invalid shape.")
        self._entries, self._sources, self._release_runs = {}, set(), set()
        self._release_history = []
        self._balance = self._opening_balance
        try:
            for entry in payload["entries"]:
                self._record(entry_id=entry["entry_id"],
                             entry_date=date.fromisoformat(entry["entry_date"]),
                             kind=entry["kind"], amount=entry["amount"],
                             source_id=entry["source_id"], run_id=entry.get("run_id"),
                             reverses_entry_id=entry.get("reverses_entry_id"),
                             ledger_receipt=entry.get("ledger_receipt"))
        except (KeyError, TypeError, ValueError) as error:
            raise ScheduleError("Saved prepaid schedule entries are invalid.") from error
        if format(self._balance, "f") != payload.get("balance"):
            raise ScheduleError("Saved prepaid schedule balance does not match its entries.")

    def record_batch(self, entries):
        """Record multiple schedule entries atomically as one reviewed batch."""
        if not isinstance(entries, (tuple, list)) or not entries:
            raise ScheduleError("A nonempty schedule entry batch is required.")
        allowed = {"entry_id", "entry_date", "kind", "amount", "source_id", "run_id",
                   "reverses_entry_id"}
        original = self._state()
        try:
            recorded = []
            for values in entries:
                if not isinstance(values, dict) or set(values) - allowed:
                    raise ScheduleError("Schedule batch entry fields are invalid.")
                recorded.append(self._record(**values))
            self._persist()
        except Exception:
            self._restore(original)
            raise
        return tuple(recorded)

    def balance_as_of(self, as_of):
        if not isinstance(as_of, date):
            raise ScheduleError("Balance date is required.")
        return format(self._balance_as_of(as_of), "f")

    def reconcile_to_ledger(self, as_of, ledger_balance):
        if not isinstance(ledger_balance, str):
            raise ScheduleError("Ledger balance must be an exact decimal string.")
        try:
            signed = Decimal(ledger_balance)
        except InvalidOperation as error:
            raise ScheduleError("Ledger balance is invalid.") from error
        if not signed.is_finite():
            raise ScheduleError("Ledger balance must be finite.")
        if self.normal_balance == "credit":
            signed = -signed
        scheduled = Decimal(self.balance_as_of(as_of))
        difference = scheduled - signed
        return MappingProxyType({
            "schedule_id": self.schedule_id,
            "schedule_type": self.schedule_type,
            "as_of": as_of.isoformat(),
            "scheduled_balance": format(scheduled, "f"),
            "ledger_balance": format(signed, "f"),
            "difference": format(difference, "f"),
            "tied": difference == 0,
        })

    def _balance_as_of(self, as_of):
        balance = self._opening_balance
        for entry in self._entries.values():
            if entry.entry_date > as_of:
                continue
            value = Decimal(entry.amount)
            balance += value if entry.kind in {"addition", "reversal"} else -value
        if balance < 0:
            raise ScheduleError("Historical schedule balance cannot be negative.")
        return balance


class AccrualSchedule(PrepaidSchedule):
    """Liability-side accrual schedule with the same exact addition/release math."""

    schedule_type = "accrual"
    normal_balance = "credit"
