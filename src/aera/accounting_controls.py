"""Reviewable accountant controls that do not mutate the authoritative ledger."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from .models import PostingCommand, SplitInput


class ControlError(ValueError):
    pass


@dataclass(frozen=True)
class BatchReview:
    batch_id: str
    kind: str
    entries: tuple
    status: str
    source_id: str | None = None
    approved_by: str | None = None
    reversed_by: str | None = None
    reversal_source_id: str | None = None
    rejected_by: str | None = None

    def __post_init__(self):
        if not isinstance(self.entries, (tuple, list)):
            raise ControlError("Batch entries must be a sequence.")
        frozen = []
        for entry in self.entries:
            if isinstance(entry, MappingProxyType):
                frozen.append(entry)
            elif isinstance(entry, dict):
                frozen.append(MappingProxyType(dict(entry)))
            else:
                raise ControlError("Batch entries must be mappings.")
        object.__setattr__(self, "entries", tuple(frozen))


class BatchReviewBook:
    """Review-only balanced proposals for batch journals and reclassifications."""

    _KINDS = {"journal", "reclassification", "adjustment"}

    def __init__(self):
        self._batches = {}
        self._history = []
        self._sources = set()

    @property
    def batches(self):
        return tuple(self._batches[key] for key in sorted(self._batches))

    @property
    def history(self):
        return tuple(self._history)

    def create(self, batch_id, kind, entries, source_id=None):
        if not all(isinstance(value, str) and value.strip() for value in (batch_id, kind)):
            raise ControlError("Batch ID and kind are required.")
        batch_key, kind_key = batch_id.strip(), kind.strip()
        if kind_key not in self._KINDS:
            raise ControlError("Batch kind is unsupported.")
        if batch_key in self._batches:
            raise ControlError("Batch ID already exists.")
        if not isinstance(entries, (tuple, list)) or len(entries) < 2:
            raise ControlError("A batch requires at least two entries.")
        normalized = []
        total = Decimal("0")
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"account_id", "amount", "memo"}:
                raise ControlError("Batch entries must contain account, amount, and memo.")
            account_id, memo, amount = entry["account_id"], entry["memo"], entry["amount"]
            if (not isinstance(account_id, str) or not account_id.strip() or
                    not isinstance(memo, str) or not memo.strip()):
                raise ControlError("Batch entry account and memo are invalid.")
            if not isinstance(amount, str):
                raise ControlError("Batch entry amount must be an exact decimal string.")
            try:
                value = Decimal(amount)
            except InvalidOperation as error:
                raise ControlError("Batch entry amount is invalid.") from error
            if not value.is_finite():
                raise ControlError("Batch entry amount must be finite.")
            normalized.append(MappingProxyType({"account_id": account_id.strip(),
                                                "amount": format(value, "f"),
                                                "memo": memo.strip()}))
            total += value
        if total != 0:
            raise ControlError("Batch entries must balance to zero.")
        source_key = source_id.strip() if isinstance(source_id, str) else source_id
        if source_id is not None and (not isinstance(source_id, str) or not source_key):
            raise ControlError("Batch source ID must be a nonempty string.")
        if source_key is not None and source_key in self._sources:
            raise ControlError("Batch source ID was already recorded.")
        batch = BatchReview(batch_key, kind_key, tuple(normalized), "draft", source_key)
        self._batches[batch_key] = batch
        self._history.append(batch)
        if source_key is not None:
            self._sources.add(source_key)
        return batch

    def _get(self, batch_id):
        key = batch_id.strip() if isinstance(batch_id, str) else batch_id
        batch = self._batches.get(key)
        if batch is None:
            raise ControlError("Batch was not found.")
        return key, batch

    def approve(self, batch_id, actor):
        key, batch = self._get(batch_id)
        if batch.status != "draft":
            raise ControlError("Only draft batches can be approved.")
        if not isinstance(actor, str) or not actor.strip():
            raise ControlError("A batch approver is required.")
        updated = BatchReview(batch.batch_id, batch.kind, batch.entries, "approved",
                              batch.source_id, actor.strip())
        self._batches[key] = updated
        self._history.append(updated)
        return updated

    def as_posting_command(self, batch_id, *, command_id, company_id, posted_on,
                           currency, description):
        _, batch = self._get(batch_id)
        if batch.status != "approved":
            raise ControlError("Only approved batches can enter the posting boundary.")
        if not all(isinstance(value, str) and value.strip()
                   for value in (command_id, company_id, posted_on, currency, description)):
            raise ControlError("Posting command metadata is required.")
        splits = tuple(SplitInput(entry["account_id"], entry["amount"], entry["memo"])
                       for entry in batch.entries)
        return PostingCommand(command_id.strip(), company_id.strip(), posted_on.strip(),
                              currency.strip(), description.strip(), splits)

    def reject(self, batch_id, actor):
        key, batch = self._get(batch_id)
        if batch.status != "draft":
            raise ControlError("Only draft batches can be rejected.")
        if not isinstance(actor, str) or not actor.strip():
            raise ControlError("A batch reviewer is required.")
        updated = BatchReview(batch.batch_id, batch.kind, batch.entries, "rejected",
                              batch.source_id, None, None, None, actor.strip())
        self._batches[key] = updated
        self._history.append(updated)
        return updated

    def reverse(self, batch_id, actor, source_id):
        key, batch = self._get(batch_id)
        if batch.status != "approved":
            raise ControlError("Only approved batches can be reversed.")
        if not isinstance(actor, str) or not actor.strip() or not isinstance(source_id, str) or not source_id.strip():
            raise ControlError("A reversal actor and source ID are required.")
        source_key = source_id.strip()
        if source_key in self._sources:
            raise ControlError("Reversal source ID was already recorded.")
        updated = BatchReview(batch.batch_id, batch.kind, batch.entries, "reversed",
                              batch.source_id, batch.approved_by, actor.strip(), source_key)
        self._batches[key] = updated
        self._history.append(updated)
        self._sources.add(source_key)
        return updated


@dataclass(frozen=True)
class CloseChecklist:
    checklist_id: str
    period_end: date
    owner: str
    tasks: dict
    status: str
    source_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.tasks, dict) and not isinstance(self.tasks, MappingProxyType):
            raise ControlError("Checklist tasks must be a mapping.")
        object.__setattr__(self, "tasks", MappingProxyType(dict(self.tasks)))


class CloseChecklistBook:
    def __init__(self):
        self._items = {}
        self._history = []
        self._sources = set()

    @property
    def history(self):
        return tuple(self._history)

    def create(self, checklist_id, period_end, owner, tasks, source_id=None):
        if not all(isinstance(value, str) and value.strip() for value in (checklist_id, owner)):
            raise ControlError("Checklist ID and owner are required.")
        if not isinstance(period_end, date) or not isinstance(tasks, (tuple, list)) or not tasks:
            raise ControlError("Period end and nonempty checklist tasks are required.")
        normalized_tasks = tuple(task.strip() for task in tasks) if all(isinstance(task, str) for task in tasks) else ()
        if any(not isinstance(task, str) or not task.strip() for task in tasks) or len(set(normalized_tasks)) != len(normalized_tasks):
            raise ControlError("Checklist tasks must be unique nonempty strings.")
        source_key = None
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise ControlError("Checklist source ID must be a nonempty string.")
            source_key = source_id.strip()
            if source_key in self._sources:
                raise ControlError("Checklist source ID was already recorded.")
        key = checklist_id.strip()
        if key in self._items:
            raise ControlError("Checklist ID already exists.")
        item = CloseChecklist(key, period_end, owner.strip(),
                              MappingProxyType({task: False for task in normalized_tasks}), "open", source_key)
        self._items[key] = item
        if source_key is not None:
            self._sources.add(source_key)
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
        if item.tasks[task_key]:
            return item
        tasks = dict(item.tasks)
        tasks[task_key] = True
        status = "complete" if all(tasks.values()) else "open"
        updated = CloseChecklist(item.checklist_id, item.period_end, item.owner,
                                 MappingProxyType(tasks), status, item.source_id)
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
                                   item.tasks, "finalized", item.source_id)
        self._items[key] = finalized
        self._history.append(finalized)
        return finalized
