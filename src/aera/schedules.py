"""Exact-decimal prepaid/accrual schedules without ledger side effects."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from datetime import date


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


class PrepaidSchedule:
    def __init__(self, schedule_id, opening_balance="0"):
        if not isinstance(schedule_id, str) or not schedule_id.strip():
            raise ScheduleError("Schedule ID is required.")
        self.schedule_id = schedule_id.strip()
        self._balance = _money(opening_balance, "Opening balance")
        self._entries = {}
        self._sources = set()

    @property
    def balance(self):
        return format(self._balance, "f")

    @property
    def entries(self):
        return tuple(self._entries.values())

    def record(self, *, entry_id, entry_date, kind, amount, source_id):
        if not all(isinstance(value, str) and value.strip() for value in (entry_id, kind, source_id)):
            raise ScheduleError("Entry ID, kind, and source ID are required.")
        if kind not in {"addition", "release", "reversal"} or not isinstance(entry_date, date):
            raise ScheduleError("Schedule entry type or date is invalid.")
        value = _money(amount, "Entry amount")
        entry_key = entry_id.strip()
        if entry_key in self._entries:
            raise ScheduleError("Entry ID already exists.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise ScheduleError("Schedule source ID was already recorded.")
        delta = value if kind == "addition" or kind == "reversal" else -value
        if self._balance + delta < 0:
            raise ScheduleError("Schedule release exceeds available balance.")
        self._balance += delta
        entry = ScheduleEntry(entry_key, entry_date, kind, format(value, "f"), source_key)
        self._entries[entry.entry_id] = entry
        self._sources.add(source_key)
        return entry
