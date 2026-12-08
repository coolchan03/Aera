"""Reviewable accountant controls that do not mutate the authoritative ledger."""
from dataclasses import dataclass
from datetime import date


class ControlError(ValueError):
    pass


@dataclass(frozen=True)
class CloseChecklist:
    checklist_id: str
    period_end: date
    owner: str
    tasks: dict
    status: str


class CloseChecklistBook:
    def __init__(self):
        self._items = {}

    def create(self, checklist_id, period_end, owner, tasks):
        if not all(isinstance(value, str) and value.strip() for value in (checklist_id, owner)):
            raise ControlError("Checklist ID and owner are required.")
        if not isinstance(period_end, date) or not isinstance(tasks, (tuple, list)) or not tasks:
            raise ControlError("Period end and nonempty checklist tasks are required.")
        normalized_tasks = tuple(task.strip() for task in tasks) if all(isinstance(task, str) for task in tasks) else ()
        if any(not isinstance(task, str) or not task.strip() for task in tasks) or len(set(normalized_tasks)) != len(normalized_tasks):
            raise ControlError("Checklist tasks must be unique nonempty strings.")
        key = checklist_id.strip()
        if key in self._items:
            raise ControlError("Checklist ID already exists.")
        item = CloseChecklist(key, period_end, owner.strip(),
                              {task: False for task in normalized_tasks}, "open")
        self._items[key] = item
        return item

    def complete_task(self, checklist_id, task):
        item = self._items.get(checklist_id)
        if item is None or task not in item.tasks:
            raise ControlError("Checklist or task was not found.")
        tasks = dict(item.tasks)
        tasks[task] = True
        status = "complete" if all(tasks.values()) else "open"
        updated = CloseChecklist(item.checklist_id, item.period_end, item.owner, tasks, status)
        self._items[checklist_id] = updated
        return updated
