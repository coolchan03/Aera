"""Reviewable accountant controls that do not mutate the authoritative ledger."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import sqlite3

from .models import PostingCommand, SplitInput


class ControlError(ValueError):
    pass


class ClosingControlError(ControlError):
    pass


class SQLiteClosingControlStore:
    """Integrity-checked durable snapshots for period close evidence."""

    def __init__(self, path):
        try:
            self._path = str(path)
            if not self._path.strip():
                raise ValueError
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS closing_control_state ("
                        "book_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                        "payload_hash TEXT NOT NULL, payload TEXT NOT NULL)")
        except (OSError, sqlite3.Error, TypeError, ValueError) as error:
            raise ClosingControlError("Closing controls storage could not be opened.") from error

    def load(self, book_id):
        try:
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                row = connection.execute(
                    "SELECT revision,payload_hash,payload FROM closing_control_state WHERE book_id=?",
                    (book_id,)).fetchone()
            if row is None:
                return None
            revision, digest, payload = row
            value = json.loads(payload)
            if _closing_digest(value) != digest:
                raise ClosingControlError("Closing controls snapshot failed its integrity check.")
            return revision, value
        except ClosingControlError:
            raise
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError) as error:
            raise ClosingControlError("Closing controls snapshot could not be read.") from error

    def save(self, book_id, expected_revision, value):
        try:
            payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                                 sort_keys=True, separators=(",", ":"))
            digest = _closing_digest(value)
            with closing(sqlite3.connect(self._path, timeout=10)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT revision FROM closing_control_state WHERE book_id=?",
                        (book_id,)).fetchone()
                    current = row[0] if row else 0
                    if current != expected_revision:
                        raise ClosingControlError("Closing controls changed; reload before saving.")
                    connection.execute(
                        "INSERT INTO closing_control_state VALUES(?,?,?,?) "
                        "ON CONFLICT(book_id) DO UPDATE SET revision=excluded.revision, "
                        "payload_hash=excluded.payload_hash,payload=excluded.payload",
                        (book_id, current + 1, digest, payload))
            return current + 1
        except ClosingControlError:
            raise
        except (sqlite3.Error, TypeError, ValueError) as error:
            raise ClosingControlError("Closing controls snapshot could not be saved.") from error


def _closing_digest(value):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class ClosingControlBook:
    """Durable close checklists, source workpapers, notes and dated dimensions."""

    def __init__(self, store, book_id, *, create=False):
        if not isinstance(store, SQLiteClosingControlStore):
            raise ClosingControlError("Closing controls require SQLiteClosingControlStore.")
        if not isinstance(book_id, str) or not book_id.strip():
            raise ClosingControlError("Closing controls need a company book identity.")
        self._store, self._book_id, self._revision = store, book_id.strip(), 0
        saved = store.load(self._book_id)
        if saved is None:
            if create is not True:
                raise ClosingControlError("Closing controls book was not found.")
            self._payload_state = {"checklist_history": [], "workpapers": [],
                                  "notes": [], "dimensions": []}
            self._revision = store.save(self._book_id, 0, self._payload_state)
        else:
            self._revision, self._payload_state = saved
        self._install(self._payload_state)

    def _install(self, payload):
        if (not isinstance(payload, dict) or set(payload) !=
                {"checklist_history", "workpapers", "notes", "dimensions"}):
            raise ClosingControlError("Closing controls snapshot has an invalid shape.")
        book = CloseChecklistBook()
        for row in payload["checklist_history"]:
            try:
                item = CloseChecklist(row["checklist_id"], date.fromisoformat(row["period_end"]),
                                      row["owner"], row["tasks"], row["status"], row["source_id"])
            except (KeyError, TypeError, ValueError) as error:
                raise ClosingControlError("Saved close checklist history is invalid.") from error
            book._history.append(item)
            book._items[item.checklist_id] = item
            if item.source_id:
                book._sources.add(item.source_id)
        self._checklists = book
        self._workpapers = tuple(_freeze_closing(row) for row in payload["workpapers"])
        self._notes = tuple(_freeze_closing(row) for row in payload["notes"])
        self._dimensions = tuple(_freeze_closing(row) for row in payload["dimensions"])

    def _payload(self):
        return deepcopy(self._payload_state)

    def _commit(self, payload):
        revision = self._store.save(self._book_id, self._revision, payload)
        self._revision, self._payload_state = revision, payload
        self._install(payload)
        return revision

    @property
    def revision(self):
        return self._revision

    @property
    def checklists(self):
        return self._checklists.history

    @property
    def workpapers(self):
        return self._workpapers

    @property
    def notes(self):
        return self._notes

    @property
    def dimension_history(self):
        return self._dimensions

    def _append_checklist_event(self, operation, *args, **kwargs):
        payload = self._payload()
        try:
            result = getattr(self._checklists, operation)(*args, **kwargs)
            payload["checklist_history"] = [
                {"checklist_id": item.checklist_id, "period_end": item.period_end.isoformat(),
                 "owner": item.owner, "tasks": dict(item.tasks), "status": item.status,
                 "source_id": item.source_id}
                for item in self._checklists.history]
            self._commit(payload)
            return result
        except Exception:
            self._install(self._payload_state)
            raise

    def create_checklist(self, *args, **kwargs):
        return self._append_checklist_event("create", *args, **kwargs)

    def complete_checklist_task(self, *args, **kwargs):
        return self._append_checklist_event("complete_task", *args, **kwargs)

    def finalize_checklist(self, *args, **kwargs):
        return self._append_checklist_event("finalize", *args, **kwargs)

    def _source_ids(self):
        sources = {row["source_id"] for group in (self._payload_state["notes"],
                                                   self._payload_state["dimensions"])
                   for row in group if row.get("source_id")}
        sources.update(source for row in self._payload_state["workpapers"]
                       for source in row["source_ids"])
        sources.update(item.source_id for item in self._checklists.history if item.source_id)
        return sources

    def record_workpaper(self, workpaper_id, period_end, kind, data, *, source_ids, author):
        if any(not isinstance(value, str) or not value.strip()
               for value in (workpaper_id, kind, author)) or type(period_end) is not date:
            raise ClosingControlError("Workpaper identity, period, kind and author are required.")
        if not isinstance(data, dict) or not isinstance(source_ids, (tuple, list)) or not source_ids:
            raise ClosingControlError("Workpaper data and source links are required.")
        try:
            clean_data = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError) as error:
            raise ClosingControlError("Workpaper data must be finite JSON.") from error
        normalized_sources = tuple(_closing_identifier(value, "Workpaper source ID")
                                   for value in source_ids)
        if len(set(normalized_sources)) != len(normalized_sources):
            raise ClosingControlError("Workpaper source IDs must be unique.")
        payload = self._payload()
        key = _closing_identifier(workpaper_id, "Workpaper ID")
        if any(row["workpaper_id"] == key for row in payload["workpapers"]):
            raise ClosingControlError("Workpaper ID already exists.")
        if any(source in self._source_ids() for source in normalized_sources):
            raise ClosingControlError("Workpaper source ID was already recorded.")
        row = {"workpaper_id": key, "period_end": period_end.isoformat(),
               "kind": kind.strip(), "data": clean_data, "source_ids": list(normalized_sources),
               "author": author.strip(), "data_sha256": _closing_digest(clean_data)}
        payload["workpapers"].append(row)
        self._commit(payload)
        return self._workpapers[-1]

    def record_note(self, note_id, period_end, text, actor, *, source_id=None):
        if (not all(isinstance(value, str) and value.strip() for value in (note_id, text, actor))
                or type(period_end) is not date):
            raise ClosingControlError("Note identity, period, text and actor are required.")
        payload = self._payload()
        key = note_id.strip()
        if any(row["note_id"] == key for row in payload["notes"]):
            raise ClosingControlError("Close note ID already exists.")
        source = _closing_identifier(source_id, "Note source ID") if source_id is not None else None
        if source and source in self._source_ids():
            raise ClosingControlError("Close note source ID was already recorded.")
        row = {"note_id": key, "period_end": period_end.isoformat(), "text": text.strip(),
               "actor": actor.strip(), "source_id": source}
        payload["notes"].append(row)
        self._commit(payload)
        return self._notes[-1]

    def assign_dimension(self, transaction_id, dimension, value, effective_on, *, source_id, actor):
        if (not all(isinstance(item, str) and item.strip()
                    for item in (transaction_id, dimension, value, source_id, actor))
                or type(effective_on) is not date):
            raise ClosingControlError("Dimension assignment fields are required.")
        payload = self._payload()
        source = source_id.strip()
        if source in self._source_ids():
            raise ClosingControlError("Dimension source ID was already recorded.")
        row = {"transaction_id": transaction_id.strip(), "dimension": dimension.strip(),
               "value": value.strip(), "effective_on": effective_on.isoformat(),
               "source_id": source, "actor": actor.strip()}
        payload["dimensions"].append(row)
        self._commit(payload)
        return self._dimensions[-1]

    def dimension_as_of(self, transaction_id, dimension, on_date):
        if (not isinstance(transaction_id, str) or not transaction_id.strip()
                or not isinstance(dimension, str) or not dimension.strip()
                or type(on_date) is not date):
            raise ClosingControlError("Dimension lookup identity and date are required.")
        candidates = [(date.fromisoformat(row["effective_on"]), index, row)
                      for index, row in enumerate(self._dimensions)
                      if row["transaction_id"] == transaction_id.strip()
                      and row["dimension"] == dimension.strip()
                      and date.fromisoformat(row["effective_on"]) <= on_date]
        return max(candidates, default=(None, None, None), key=lambda item: (item[0], item[1]))[2]


def _closing_identifier(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ClosingControlError(f"{label} is required.")
    return value.strip()


def _freeze_closing(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze_closing(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_closing(item) for item in value)
    return value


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
