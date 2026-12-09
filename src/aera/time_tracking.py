"""Review-gated, source-linked job time records and labor cost estimates."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from types import MappingProxyType


class TimeTrackingError(ValueError):
    pass


def _decimal(value, label, *, positive=False):
    if not isinstance(value, str):
        raise TimeTrackingError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise TimeTrackingError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount < 0 or (positive and amount == 0):
        qualifier = "positive and finite" if positive else "finite and nonnegative"
        raise TimeTrackingError(f"{label} must be {qualifier}.")
    return amount


def _format(value):
    return format(value, "f")


@dataclass(frozen=True)
class TimeEntry:
    entry_id: str
    worker_id: str
    job_id: str
    cost_code: str
    hours: str
    burdened_rate: str
    occurred_on: date
    source_id: str
    billable: bool
    status: str = "pending"
    approved_by: str | None = None
    approved_on: date | None = None


class TimeEntryBook:
    """Record employee/subcontractor time without treating it as a ledger post."""

    def __init__(self):
        self._entries = {}
        self._sources = set()

    @property
    def entries(self):
        return tuple(self._entries[key] for key in sorted(self._entries))

    def record_entry(self, entry_id, worker_id, job_id, cost_code, hours, burdened_rate,
                     occurred_on, source_id, *, billable=False):
        values = (entry_id, worker_id, job_id, cost_code, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise TimeTrackingError("Entry, worker, job, cost-code, and source IDs are required.")
        key, worker, job, code, source = (value.strip() for value in values)
        if key in self._entries or source in self._sources:
            raise TimeTrackingError("Time entry or source ID already exists.")
        if type(occurred_on) is not date or type(billable) is not bool:
            raise TimeTrackingError("Work date and billable flag are invalid.")
        hour_value = _decimal(hours, "Hours", positive=True)
        rate_value = _decimal(burdened_rate, "Burdened labor rate")
        entry = TimeEntry(key, worker, job, code, _format(hour_value), _format(rate_value),
                          occurred_on, source, billable)
        self._entries[key] = entry
        self._sources.add(source)
        return entry

    def approve(self, entry_id, reviewer_id, approved_on):
        key = entry_id.strip() if isinstance(entry_id, str) else entry_id
        reviewer = reviewer_id.strip() if isinstance(reviewer_id, str) else reviewer_id
        if not isinstance(key, str) or key not in self._entries:
            raise TimeTrackingError("Known time-entry ID is required.")
        if not isinstance(reviewer, str) or not reviewer or type(approved_on) is not date:
            raise TimeTrackingError("Reviewer and approval date are required.")
        entry = self._entries[key]
        if entry.status == "approved":
            if entry.approved_by == reviewer and entry.approved_on == approved_on:
                return entry
            raise TimeTrackingError("Approved time entry cannot be changed.")
        if approved_on < entry.occurred_on:
            raise TimeTrackingError("Approval cannot predate the work entry.")
        approved = TimeEntry(entry.entry_id, entry.worker_id, entry.job_id, entry.cost_code,
                             entry.hours, entry.burdened_rate, entry.occurred_on,
                             entry.source_id, entry.billable, "approved", reviewer, approved_on)
        self._entries[key] = approved
        return approved

    def summarize(self, job_id, *, period_start, period_end):
        if not isinstance(job_id, str) or not job_id.strip():
            raise TimeTrackingError("Job ID is required.")
        if (type(period_start) is not date or type(period_end) is not date or
                period_start > period_end):
            raise TimeTrackingError("Time summary period must be a valid date range.")
        selected = tuple(entry for entry in self._entries.values()
                         if entry.job_id == job_id.strip() and
                         period_start <= entry.occurred_on <= period_end)
        approved = tuple(entry for entry in selected if entry.status == "approved")
        pending = tuple(entry for entry in selected if entry.status == "pending")
        approved_hours = sum((Decimal(entry.hours) for entry in approved), Decimal("0"))
        pending_hours = sum((Decimal(entry.hours) for entry in pending), Decimal("0"))
        billable_hours = sum((Decimal(entry.hours) for entry in approved if entry.billable), Decimal("0"))
        loaded_cost = sum((Decimal(entry.hours) * Decimal(entry.burdened_rate)
                           for entry in approved), Decimal("0"))
        hours_by_code = {}
        for entry in approved:
            code = entry.cost_code
            hours_by_code[code] = hours_by_code.get(code, Decimal("0")) + Decimal(entry.hours)
        return MappingProxyType({
            "job_id": job_id.strip(),
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "approved_hours": _format(approved_hours),
            "pending_hours": _format(pending_hours),
            "billable_hours": _format(billable_hours),
            "estimated_loaded_labor_cost": _format(loaded_cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "approved_hours_by_code": MappingProxyType({key: _format(value)
                                                         for key, value in sorted(hours_by_code.items())}),
            "source_ids": tuple(sorted(entry.source_id for entry in approved)),
            "pending_source_ids": tuple(sorted(entry.source_id for entry in pending)),
            "approved_entry_count": len(approved),
            "pending_entry_count": len(pending),
            "complete": not pending,
        })
