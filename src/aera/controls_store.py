"""Persistence and native-posting workflows for accountant controls (M09).

Saved records live in the raw JSON group ``control_records``: workpapers, dimension versions,
closing checklists, posted batches, reclassifications and posted adjusting entries. Every ledger
posting goes through the common CompanyService.post boundary with deterministic command IDs.
Nothing here invents a balance, rate or tax rule.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from aera import chart_records
from aera.batch import validate_batch
from aera.company_records import load_state, update_group
from aera.controls import (AdjustingProposal, ClosingChecklist, ControlError, Entry, Line,
                           approve_adjusting_entry, check_postable, plan_reclassification,
                           propose_adjusting_entry)
from aera.dimensions import DimensionVersions
from aera.import_posting import reverse_batch
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.workpapers import WorkpaperLog

GROUP = "control_records"


class ControlStoreError(ValueError):
    """Refused with a reason. Nothing more was posted or saved when this is raised."""


def _raw(store):
    raw = load_state(store).get(GROUP) or {}
    if not isinstance(raw, dict):
        raise ControlStoreError("saved control records are damaged.")
    return raw


def _save_key(store, key, value):
    def mutate(raw):
        if not isinstance(raw, dict):
            raw = {}
        updated = dict(raw)
        updated[key] = value
        return updated, None

    update_group(store, GROUP, dict, mutate)


def _decimal(value, label):
    try:
        number = value if type(value) is Decimal else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ControlStoreError(f"{label} is not a number.") from None
    if not number.is_finite() or number.as_tuple().exponent < -2:
        raise ControlStoreError(f"{label} must be a finite amount with at most two decimal places.")
    return number.quantize(Decimal("0.01"))


def _night(store):
    snapshot = store.read()
    return snapshot.metadata, snapshot.closed_through


def _prevalidate(service, path, commands):
    """Validate every command before the first post. Raises ControlStoreError."""
    if not commands:
        raise ControlStoreError("There is nothing to post.")
    validator = getattr(service, "validate", None)
    try:
        if callable(validator):
            for command in commands:
                validator(path, command)
            return
        inspect = getattr(service, "inspect", None)
        if callable(inspect):
            from aera.validation import validate_posting
            _snapshot, native = inspect(path)
            for command in commands:
                validate_posting(command, native.book)
            return
    except (ValueError, PermissionError) as error:
        raise ControlStoreError(f"Posting refused before anything was posted: {error}") from None


def _post_many(service, path, commands, actor):
    receipts = []
    for command in commands:
        try:
            receipts.append(post_and_record(service, path, command, actor=actor))
        except (ValueError, PermissionError) as error:
            raise ControlStoreError(f"Posting stopped: {error}") from None
    return receipts


# --- workpapers -------------------------------------------------------------------------------

def workpaper_log(store):
    return WorkpaperLog.from_list(_raw(store).get("workpapers", []))


def save_workpaper_log(store, log):
    _save_key(store, "workpapers", log.to_list())


def add_workpaper_note(store, workpaper_id, author_role, text):
    log = workpaper_log(store)
    try:
        note = log.add_note(workpaper_id, author_role, text)
    except ValueError as error:
        raise ControlStoreError(str(error)) from None
    save_workpaper_log(store, log)
    return note


def resolve_workpaper_note(store, note_id, resolved_by_role):
    log = workpaper_log(store)
    try:
        note = log.resolve(note_id, resolved_by_role)
    except (KeyError, ValueError) as error:
        raise ControlStoreError(f"Could not resolve workpaper note: {error}") from None
    save_workpaper_log(store, log)
    return note


def workpaper_notes(store, workpaper_id):
    return workpaper_log(store).notes(workpaper_id)


# --- dimension versions -----------------------------------------------------------------------

def dimension_versions(store):
    try:
        return DimensionVersions.from_list(_raw(store).get("dimension_versions", []))
    except ValueError as error:
        raise ControlStoreError(str(error)) from None


def save_dimension_version(store, account_id, dimension, value, effective_on):
    versions = dimension_versions(store)
    try:
        version = versions.set(account_id, dimension, value, effective_on)
    except ValueError as error:
        raise ControlStoreError(str(error)) from None
    _save_key(store, "dimension_versions", versions.to_list())
    return version


def dimension_history(store, account_id, dimension):
    return dimension_versions(store).history(account_id, dimension)


def dimension_value_on(store, account_id, dimension, on):
    try:
        return dimension_versions(store).value_on(account_id, dimension, on)
    except ValueError as error:
        raise ControlStoreError(str(error)) from None


# --- closing checklist ------------------------------------------------------------------------

def _encode_checklist(checklist):
    return {"period": checklist.period, "items": list(checklist.items),
            "completed": dict(checklist.completed)}


def _checklist_from_raw(raw, period):
    fields = {"period", "items", "completed"}
    if not isinstance(raw, dict) or set(raw) != fields:
        raise ControlStoreError(f"The saved checklist for {period!r} is damaged.")
    if not isinstance(raw["items"], list) or not all(isinstance(i, str) for i in raw["items"]):
        raise ControlStoreError(f"The saved checklist for {period!r} is damaged.")
    completed = raw["completed"]
    if not isinstance(completed, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in completed.items()):
        raise ControlStoreError(f"The saved checklist for {period!r} is damaged.")
    try:
        checklist = ClosingChecklist(raw["period"], raw["items"], completed)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    if period != checklist.period or not set(completed) <= set(checklist.items):
        raise ControlStoreError(f"The saved checklist for {period!r} is damaged.")
    return checklist


def get_checklist(store, period):
    checklists = _raw(store).get("closing_checklists", {})
    if not isinstance(checklists, dict):
        raise ControlStoreError("saved closing checklists are damaged.")
    raw = checklists.get(str(period))
    return None if raw is None else _checklist_from_raw(raw, str(period))


def _save_checklist(store, checklist):
    checklists = _raw(store).get("closing_checklists", {})
    if not isinstance(checklists, dict):
        raise ControlStoreError("saved closing checklists are damaged.")
    updated = dict(checklists)
    updated[checklist.period] = _encode_checklist(checklist)
    _save_key(store, "closing_checklists", updated)


def save_checklist(store, period, items, completed=None):
    try:
        checklist = ClosingChecklist(str(period), items, completed)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    if completed and not set(completed) <= set(checklist.items):
        raise ControlStoreError("Completed checklist items must be in the checklist.")
    _save_checklist(store, checklist)
    return checklist


def complete_checklist_item(store, period, item, by):
    checklist = get_checklist(store, period)
    if checklist is None:
        raise ControlStoreError(f"No closing checklist is saved for {period!r}.")
    try:
        updated = checklist.complete(item, by)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    _save_checklist(store, updated)
    return updated


def assert_checklist_complete(store, period):
    checklist = get_checklist(store, period)
    if checklist is None:
        raise ControlStoreError(f"Create and complete the closing checklist for {period!r} first.")
    if not checklist.can_close():
        raise ControlStoreError("Open closing checklist items: " + ", ".join(checklist.open_items()))
    return checklist


def close_period_with_checklist(store, closed_through, *, actor, expected_generation, period=None):
    """Close a period only after every checklist item is complete. The checklist is checked first;
    the lock then goes through CompanyStore.close_period so the audit event is written normally."""
    day = closed_through if type(closed_through) is date else None
    if day is None:
        try:
            day = date.fromisoformat(str(closed_through))
        except ValueError:
            raise ControlStoreError("Closed-through date must be YYYY-MM-DD.") from None
    chosen = period or day.strftime("%Y-%m")
    assert_checklist_complete(store, chosen)
    try:
        return store.close_period(day, actor=actor, expected_generation=expected_generation)
    except ValueError as error:
        raise ControlStoreError(str(error)) from None


# --- batch posting and reversal ---------------------------------------------------------------

def _known_accounts(store, service):
    chart = chart_records.read_chart(store)
    if chart is not None:
        return {a["account_id"] for a in chart.get("accounts", [])}
    known = {account for posting in read_postings(store) for account, _value in posting["splits"]}
    if known:
        return known
    inspect = getattr(service, "inspect", None)
    if callable(inspect):
        _snapshot, native = inspect(store.path)
        return {a.account_id for a in native.book.accounts}
    return set()


def _batch_entries(entries):
    if not isinstance(entries, (list, tuple)) or not entries:
        raise ControlStoreError("The batch has no entries.")
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ControlStoreError("Each batch entry must be an object.")
        eid = str(entry.get("id", "")).strip()
        if not eid:
            raise ControlStoreError("Each batch entry needs an id.")
        splits = []
        for split in entry.get("splits", ()):
            if not isinstance(split, (list, tuple)) or len(split) not in (2, 3):
                raise ControlStoreError(f"Entry {eid} has a split that is not (account, amount).")
            account = str(split[0]).strip()
            amount = split[1] if type(split[1]) is Decimal else _decimal(split[1], "Split amount")
            memo = str(split[2]).strip() if len(split) == 3 and split[2] is not None else ""
            splits.append((account, amount, memo))
        out.append({"id": eid, "posted_on": str(entry.get("posted_on", "")).strip(),
                    "description": str(entry.get("description", "") or "").strip(),
                    "splits": splits})
    return out


def _batch_commands(entries, batch_id, company_id, currency):
    commands = []
    for entry in entries:
        command_id = str(uuid5(NAMESPACE_URL,
                               f"aera-batch:{company_id}:{batch_id}:{entry['id']}"))
        description = (entry["description"] or f"Batch {batch_id} entry {entry['id']}")[:300]
        splits = tuple(SplitInput(account, format(amount, "f"), memo)
                       for account, amount, memo in entry["splits"])
        commands.append(PostingCommand(command_id, company_id, entry["posted_on"], currency,
                                       description, splits))
    return commands


def _stored_entries(entries):
    return [{"id": e["id"], "posted_on": e["posted_on"], "description": e["description"],
             "splits": [[account, format(amount, "f"), memo] for account, amount, memo in e["splits"]]}
            for e in entries]


def _batches(store):
    batches = _raw(store).get("batches", {})
    if not isinstance(batches, dict):
        raise ControlStoreError("saved batches are damaged.")
    return dict(batches)


def post_batch(store, service, batch_id, entries, *, actor):
    """Validate every entry, post each through CompanyService.post with deterministic IDs, and save
    the batch record. A retry with the same batch and entries returns the same native receipts and
    posts nothing twice. A changed entry set under the same batch id is refused."""
    if service is None:
        raise ControlStoreError("No ledger engine is available. Nothing was posted.")
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise ControlStoreError("A batch id is required.")
    batch_id = batch_id.strip()
    parsed = _batch_entries(entries)
    metadata, _closed = _night(store)
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    known = _known_accounts(store, service)
    report = validate_batch(
        [{"id": e["id"], "posted_on": e["posted_on"],
          "splits": [(a, amount) for a, amount, _memo in e["splits"]]} for e in parsed], known)
    if not report.ok:
        raise ControlStoreError("Batch refused: " + "; ".join(
            f"{issue.code} ({issue.entry_id}): {issue.message}" for issue in report.issues))
    encoded = _stored_entries(parsed)
    existing = _batches(store).get(batch_id)
    if existing is not None:
        if existing.get("entries") != encoded:
            raise ControlStoreError("That batch id is already saved with different entries.")
        if existing.get("status") == "posted":
            return {"batch_id": batch_id, "status": "posted",
                    "command_ids": existing.get("command_ids", []),
                    "native_transaction_ids": existing.get("native_transaction_ids", []),
                    "posted": len(existing.get("command_ids", []))}
    commands = _batch_commands(parsed, batch_id, company_id, currency)
    _prevalidate(service, store.path, commands)
    receipts = []
    progress = list(existing.get("native_transaction_ids", [])) if existing else []
    for index, command in enumerate(commands):
        receipt = _post_many(service, store.path, [command], actor)[0]
        receipts.append(receipt)
        if index < len(progress):
            progress[index] = receipt.native_transaction_id
        else:
            progress.append(receipt.native_transaction_id)
        record = {"batch_id": batch_id, "entries": encoded, "actor": actor,
                  "command_ids": [c.command_id for c in commands],
                  "native_transaction_ids": progress,
                  "status": "posted" if len(progress) == len(commands) else "partial"}
        saved = _batches(store)
        saved[batch_id] = record
        _save_key(store, "batches", saved)
    saved = _batches(store)
    record = saved.get(batch_id)
    return {"batch_id": batch_id, "status": record["status"],
            "command_ids": record["command_ids"],
            "native_transaction_ids": record["native_transaction_ids"],
            "posted": len(record["command_ids"])}


def reverse_posted_batch(store, service, batch_id, reversal_date, reason, *, actor):
    """Post one reversal per entry of a saved batch with deterministic IDs and save the reversal."""
    if service is None:
        raise ControlStoreError("No ledger engine is available. Nothing was posted.")
    batches = _batches(store)
    record = batches.get(batch_id)
    if record is None:
        raise ControlStoreError(f"No saved batch with id {batch_id!r}.")
    if record.get("reversed"):
        reversal = record["reversal"]
        return {"batch_id": batch_id, "status": "reversed", "command_ids": reversal["command_ids"],
                "native_transaction_ids": reversal["native_transaction_ids"]}
    if not reason or not reason.strip():
        raise ControlStoreError("A batch reversal requires a reason.")
    metadata, closed = _night(store)
    try:
        check_postable(reversal_date, closed.isoformat() if closed else None)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    parsed = []
    for stored in record["entries"]:
        parsed.append({"id": stored["id"], "posted_on": stored["posted_on"],
                       "description": stored["description"],
                       "splits": [(s[0], Decimal(s[1]), s[2] if len(s) > 2 else "")
                                  for s in stored["splits"]]})
    originals = _batch_commands(parsed, batch_id, metadata["company_id"],
                                metadata.get("currency", "USD") or "USD")
    try:
        reversals = reverse_batch(originals, reversal_date, reason.strip())
    except ValueError as error:
        raise ControlStoreError(str(error)) from None
    _prevalidate(service, store.path, reversals)
    receipts = _post_many(service, store.path, reversals, actor)
    record = dict(record)
    record["reversed"] = True
    record["reversal"] = {"reversal_date": reversal_date, "reason": reason.strip(), "actor": actor,
                          "command_ids": [c.command_id for c in reversals],
                          "native_transaction_ids": [r.native_transaction_id for r in receipts]}
    batches[batch_id] = record
    _save_key(store, "batches", batches)
    return {"batch_id": batch_id, "status": "reversed",
            "command_ids": record["reversal"]["command_ids"],
            "native_transaction_ids": record["reversal"]["native_transaction_ids"]}


# --- reclassification and adjusting entries ---------------------------------------------------

def _posting_lines(posting):
    return tuple(Line(account, Decimal(str(value))) for account, value in posting["splits"])


def post_reclassification(store, service, entry_id, from_account, to_account, reversal_date,
                          reason, *, approved, actor, replacement_date=None):
    """Post an approved reclassification as a reversal and a replacement, linked to the original."""
    if service is None:
        raise ControlStoreError("No ledger engine is available. Nothing was posted.")
    if not reason or not reason.strip():
        raise ControlStoreError("A reclassification requires a reason.")
    if not approved:
        raise ControlStoreError("A reclassification requires explicit approval.")
    posting = next((p for p in read_postings(store) if p["command_id"] == entry_id), None)
    if posting is None:
        raise ControlStoreError(f"No saved posting with id {entry_id!r}.")
    metadata, closed = _night(store)
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    original = Entry(entry_id, posting["posted_on"], _posting_lines(posting))
    try:
        plan = plan_reclassification(original, from_account, to_account, reversal_date,
                                     True, closed.isoformat() if closed else None)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    replacement_day = replacement_date or reversal_date
    try:
        check_postable(replacement_day, closed.isoformat() if closed else None)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    reversal_id = str(uuid5(NAMESPACE_URL, f"aera-reclass-reversal:{company_id}:{entry_id}"))
    replacement_id = str(uuid5(NAMESPACE_URL, f"aera-reclass-replacement:{company_id}:{entry_id}"))
    commands = [
        PostingCommand(reversal_id, company_id, plan.reversal.date, currency,
                       f"Reclassification reversal of {entry_id}: {reason.strip()}"[:300],
                       tuple(SplitInput(l.account, format(l.amount, "f")) for l in plan.reversal.lines)),
        PostingCommand(replacement_id, company_id, replacement_day, currency,
                       f"Reclassification of {entry_id} to {to_account}: {reason.strip()}"[:300],
                       tuple(SplitInput(l.account, format(l.amount, "f")) for l in plan.replacement.lines)),
    ]
    _prevalidate(service, store.path, commands)
    receipts = _post_many(service, store.path, commands, actor)
    record = {"entry_id": entry_id, "from_account": from_account, "to_account": to_account,
              "reason": reason.strip(), "approved_by": actor, "reversal_date": reversal_date,
              "replacement_date": replacement_day, "reversal_command_id": reversal_id,
              "replacement_command_id": replacement_id,
              "reversal_native_transaction_id": receipts[0].native_transaction_id,
              "replacement_native_transaction_id": receipts[1].native_transaction_id}
    records = list(_raw(store).get("reclassifications", []))
    _save_key(store, "reclassifications", records + [record])
    return record


def _adjustment_lines(lines):
    out = []
    for line in lines:
        if isinstance(line, Line):
            out.append(line)
        elif isinstance(line, (list, tuple)) and len(line) == 2:
            out.append(Line(str(line[0]).strip(), _decimal(line[1], "Adjustment amount")))
        else:
            raise ControlStoreError("Each adjusting line must be (account, amount).")
    return tuple(out)


def post_adjusting_entry(store, service, proposal_id, lines, reason, proposed_by, approver,
                         posted_on, *, actor=None):
    """Approve and post an adjusting entry through the common boundary. Saves the proposal result."""
    if service is None:
        raise ControlStoreError("No ledger engine is available. Nothing was posted.")
    try:
        proposal = approve_adjusting_entry(
            propose_adjusting_entry(proposal_id, _adjustment_lines(lines), reason, proposed_by),
            approver)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    metadata, closed = _night(store)
    try:
        check_postable(posted_on, closed.isoformat() if closed else None)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    command_id = str(uuid5(NAMESPACE_URL, f"aera-adjustment:{company_id}:{proposal_id}"))
    command = PostingCommand(command_id, company_id, posted_on, currency,
                             f"Adjusting entry {proposal_id}: {reason.strip()}"[:300],
                             tuple(SplitInput(l.account, format(l.amount, "f"))
                                   for l in proposal.lines))
    _prevalidate(service, store.path, [command])
    receipt = _post_many(service, store.path, [command], actor or approver)[0]
    existing = list(_raw(store).get("posted_adjustments", []))
    if any(r["proposal_id"] == proposal_id for r in existing):
        return next(r for r in existing if r["proposal_id"] == proposal_id)
    record = {"proposal_id": proposal_id, "lines": [[l.account, format(l.amount, "f")]
                                                   for l in proposal.lines],
              "reason": reason.strip(), "proposed_by": proposed_by, "approved_by": approver,
              "posted_on": posted_on, "command_id": command_id,
              "native_transaction_id": receipt.native_transaction_id, "status": "posted",
              "reverses": "", "reversal_of": ""}
    _save_key(store, "posted_adjustments", existing + [record])
    return record


def post_adjusting_reversal(store, service, proposal_id, reversal_date, *, actor, reason):
    """Post an approved reversal of a saved posted adjusting entry."""
    if service is None:
        raise ControlStoreError("No ledger engine is available. Nothing was posted.")
    if not reason or not reason.strip():
        raise ControlStoreError("A reversal requires a reason.")
    records = list(_raw(store).get("posted_adjustments", []))
    original = next((r for r in records if r["proposal_id"] == proposal_id), None)
    if original is None:
        raise ControlStoreError(f"No posted adjusting entry {proposal_id!r}.")
    if original.get("status") == "reversed":
        raise ControlStoreError(f"Adjusting entry {proposal_id!r} is already reversed.")
    metadata, closed = _night(store)
    try:
        check_postable(reversal_date, closed.isoformat() if closed else None)
    except ControlError as error:
        raise ControlStoreError(str(error)) from None
    company_id = metadata["company_id"]
    currency = metadata.get("currency", "USD") or "USD"
    command_id = str(uuid5(NAMESPACE_URL,
                           f"aera-adjustment-reversal:{company_id}:{proposal_id}"))
    lines = [Line(account, -Decimal(amount)) for account, amount in original["lines"]]
    command = PostingCommand(command_id, company_id, reversal_date, currency,
                             f"Reversal of adjusting entry {proposal_id}: {reason.strip()}"[:300],
                             tuple(SplitInput(l.account, format(l.amount, "f")) for l in lines))
    _prevalidate(service, store.path, [command])
    receipt = _post_many(service, store.path, [command], actor)[0]
    updated = dict(original)
    updated["status"] = "reversed"
    updated["reversed_on"] = reversal_date
    updated["reversal_reason"] = reason.strip()
    updated["reversal_command_id"] = command_id
    updated["reversal_native_transaction_id"] = receipt.native_transaction_id
    _save_key(store, "posted_adjustments",
              [updated if r["proposal_id"] == proposal_id else r for r in records])
    return updated


def posted_adjustments(store):
    records = _raw(store).get("posted_adjustments", [])
    if not isinstance(records, list):
        raise ControlStoreError("saved posted adjusting entries are damaged.")
    return list(records)
