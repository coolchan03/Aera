"""Exact-decimal prepaid/accrual schedules without ledger side effects."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from datetime import date
from types import MappingProxyType


class ScheduleError(ValueError):
    pass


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


class PrepaidSchedule:
    def __init__(self, schedule_id, opening_balance="0"):
        if not isinstance(schedule_id, str) or not schedule_id.strip():
            raise ScheduleError("Schedule ID is required.")
        self.schedule_id = schedule_id.strip()
        self._opening_balance = _money(opening_balance, "Opening balance")
        self._balance = self._opening_balance
        self._entries = {}
        self._sources = set()
        self._release_runs = set()
        self._release_history = []

    @property
    def balance(self):
        return format(self._balance, "f")

    @property
    def entries(self):
        return tuple(self._entries[key] for key in sorted(self._entries))

    @property
    def release_history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._release_history)

    def record(self, *, entry_id, entry_date, kind, amount, source_id, run_id=None,
               reverses_entry_id=None):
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
        delta = value if kind_key == "addition" or kind_key == "reversal" else -value
        if self._balance + delta < 0:
            raise ScheduleError("Schedule release exceeds available balance.")
        if self._balance_as_of(entry_date) + delta < 0:
            raise ScheduleError("Schedule entry would make its effective-date balance negative.")
        self._balance += delta
        entry = ScheduleEntry(entry_key, entry_date, kind_key, format(value, "f"), source_key,
                              reversal_key)
        self._entries[entry.entry_id] = entry
        self._sources.add(source_key)
        if kind_key == "release" and run_key is not None:
            self._release_runs.add(run_key)
            self._release_history.append({"run_id": run_key, "entry_id": entry.entry_id,
                                          "entry_date": entry.entry_date,
                                          "amount": entry.amount, "source_id": entry.source_id})
        return entry

    def record_batch(self, entries):
        """Record multiple schedule entries atomically as one reviewed batch."""
        if not isinstance(entries, (tuple, list)) or not entries:
            raise ScheduleError("A nonempty schedule entry batch is required.")
        allowed = {"entry_id", "entry_date", "kind", "amount", "source_id", "run_id",
                   "reverses_entry_id"}
        original_balance = self._balance
        original_entries = dict(self._entries)
        original_sources = set(self._sources)
        original_runs = set(self._release_runs)
        original_history = list(self._release_history)
        try:
            recorded = []
            for values in entries:
                if not isinstance(values, dict) or set(values) - allowed:
                    raise ScheduleError("Schedule batch entry fields are invalid.")
                recorded.append(self.record(**values))
        except Exception:
            self._balance = original_balance
            self._entries = original_entries
            self._sources = original_sources
            self._release_runs = original_runs
            self._release_history = original_history
            raise
        return tuple(recorded)

    def balance_as_of(self, as_of):
        if not isinstance(as_of, date):
            raise ScheduleError("Balance date is required.")
        return format(self._balance_as_of(as_of), "f")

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
