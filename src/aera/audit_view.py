"""Read-only view over the saved company audit records.

Two kinds of history are read:
- "audit_events": database rows written by CompanyStore (company created, posted, account changes,
  period closed, and so on). Rows are returned newest first (highest sequence first) as dicts with
  sequence, when, action, actor, generation, details, before_hash and after_hash.
- "audit": the hash-chained records group of edits and deletes of posted transactions. The chain is
  verified with aera.audit_log.verify_chain whenever it is shown. A missing group is an empty chain.
  An unreadable or unverifiable chain returns no entries and a plain problem sentence; it is never
  hidden and never raised to the screen.
"""
import csv
import io
import json

from aera import audit_log
from aera.company_records import load_state
from aera.storage import CompanyStore


class AuditViewError(ValueError):
    """Refused with a reason. Nothing is written by this module."""


def _details_text(raw):
    """Readable summary of the stored details text (JSON object when it parses, else the raw text)."""
    if raw is None:
        return ""
    text = str(raw).strip()
    if not text:
        return ""
    try:
        value = json.loads(text)
    except ValueError:
        return text
    if isinstance(value, dict):
        return ", ".join(f"{key}={value[key]}" for key in sorted(value))
    return text


def audit_event_rows(store):
    """Saved database audit events, newest first. Raises AuditViewError when they cannot be read."""
    try:
        events = store.audit_events()
    except Exception as error:  # missing or unreadable company file
        raise AuditViewError(f"Audit events could not be read: {error}") from None
    rows = []
    for event in sorted(events, key=lambda row: row.get("sequence", 0), reverse=True):
        rows.append({
            "sequence": event.get("sequence"),
            "when": event.get("occurred_at", ""),
            "action": event.get("action", ""),
            "actor": event.get("actor", ""),
            "generation": event.get("generation"),
            "details": _details_text(event.get("details")),
            "before_hash": event.get("before_hash") or "",
            "after_hash": event.get("after_hash", ""),
        })
    return rows


def _chain_details(entry):
    parts = []
    if entry.get("reason"):
        parts.append(str(entry["reason"]))
    if entry.get("transaction_id"):
        parts.append(f"transaction {entry['transaction_id']}")
    if entry.get("command_id"):
        parts.append(f"command {entry['command_id']}")
    if entry.get("reconciled_touched"):
        parts.append("reconciled split touched")
    return "; ".join(parts)


def chain_rows(store):
    """(entries, problem). Verified hash-chained audit entries oldest first, or ([], reason).

    A company with no saved audit group gives ([], ""). A group that fails verification, or a company
    file whose records cannot be read, gives ([], plain sentence) and never raises.
    """
    try:
        state = load_state(store)
    except Exception as error:  # unreadable file, bad checksum, tampered chain refused by decode
        return [], f"Audit history could not be read: {error}"
    raw = state.get("audit")
    if raw is None:
        return [], ""
    try:
        verified = audit_log.verify_chain(raw)
    except audit_log.AuditError as error:
        return [], str(error)
    rows = []
    for entry in verified:
        rows.append({
            "sequence": entry["sequence"],
            "when": entry["timestamp"],
            "action": entry["action"],
            "actor": entry["actor"],
            "details": _chain_details(entry),
        })
    return rows, ""


def audit_csv(rows):
    """CSV text of event rows: header when,action,actor,generation,details."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["when", "action", "actor", "generation", "details"])
    for row in rows:
        writer.writerow([row.get("when", ""), row.get("action", ""), row.get("actor", ""),
                         row.get("generation", ""), row.get("details", "")])
    return out.getvalue()


def audit_summary(store):
    """Everything the audit screen shows. Unreadable parts are reported, never raised.

    Keys: events (event rows newest first), events_problem ("" when fine), chain (verified chain rows
    oldest first), chain_problem ("" when fine or absent), chain_count (number of chain rows).
    """
    events_problem = ""
    try:
        events = audit_event_rows(store)
    except AuditViewError as error:
        events = []
        events_problem = str(error)
    chain, chain_problem = chain_rows(store)
    return {"events": events, "events_problem": events_problem, "chain": chain,
            "chain_problem": chain_problem, "chain_count": len(chain)}
