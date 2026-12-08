"""Reviewable accountant controls that do not mutate the authoritative ledger."""
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType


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
        self._history = []

    @property
    def history(self):
        return tuple(self._history)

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
                              MappingProxyType({task: False for task in normalized_tasks}), "open")
        self._items[key] = item
        self._history.append(item)
        return item

    def complete_task(self, checklist_id, task):
        checklist_key = checklist_id.strip() if isinstance(checklist_id, str) else checklist_id
        task_key = task.strip() if isinstance(task, str) else task
        item = self._items.get(checklist_key)
        if item is None or task_key not in item.tasks:
            raise ControlError("Checklist or task was not found.")
        if item.status == "finalized":
            raise ControlError("Finalized checklists cannot be modified.")
        tasks = dict(item.tasks)
        tasks[task_key] = True
        status = "complete" if all(tasks.values()) else "open"
        updated = CloseChecklist(item.checklist_id, item.period_end, item.owner,
                                 MappingProxyType(tasks), status)
        self._items[checklist_key] = updated
        self._history.append(updated)
        return updated

    def finalize(self, checklist_id):
        key = checklist_id.strip() if isinstance(checklist_id, str) else checklist_id
        item = self._items.get(key)
        if item is None:
            raise ControlError("Checklist was not found.")
        if item.status == "finalized":
            return item
        if not all(item.tasks.values()):
            raise ControlError("All checklist tasks must be complete before finalization.")
        finalized = CloseChecklist(item.checklist_id, item.period_end, item.owner,
                                   item.tasks, "finalized")
        self._items[key] = finalized
        self._history.append(finalized)
        return finalized
