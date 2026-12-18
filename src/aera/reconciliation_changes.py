"""Changes to posted transactions since the last reconciliation.

Pure exact-Decimal logic over audit entries (the append-only, hash-chained "audit" records group). Entry fields:
sequence, timestamp, actor, command_id, action ("edit" or "delete"), transaction_id, before, after, reason,
reconciled_touched, hash, previous_hash. Refuses rather than guessing: a missing or unverifiable history raises
ChangeError and is never reported as zero changes.

Effect of a change on one account is before minus after (a delete's after is empty, so its effect is the prior
value). The balance change is the opposite sign: after minus before. Adjusting a beginning balance adds the
balance change of every change that touched reconciled splits, which equals subtracting their effects.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation


class ChangeError(ValueError):
    """Refused with a reason. Nothing is reported as computed when this is raised."""


@dataclass(frozen=True)
class Effect:
    account_id: str
    amount: Decimal  # before minus after


@dataclass(frozen=True)
class ChangeLine:
    sequence: int
    timestamp: str
    actor: str
    command_id: str
    action: str
    transaction_id: str
    reason: str
    reconciled_touched: bool
    effects: tuple  # of Effect
    bank_lines: tuple = ()  # provider IDs of saved bank lines whose posting this change changed or removed

    def effect_on(self, account_id):
        """Effect on one account. An account the transaction does not touch has an effect of exactly zero."""
        for effect in self.effects:
            if effect.account_id == account_id:
                return effect.amount
        return Decimal("0")


@dataclass(frozen=True)
class BeginningBalance:
    account_id: str
    previous_ending: Decimal
    adjustment: Decimal
    adjusted: Decimal
    changes: tuple  # every change in the window, for display
    reconciled_changes: tuple  # the subset that touched reconciled splits; these drive the adjustment
    no_changes: bool


def _dec(value, name):
    if isinstance(value, bool) or not isinstance(value, (str, Decimal)):
        raise ChangeError(f"{name} must be a decimal string")
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ChangeError(f"{name} must be a decimal string") from None
    if not number.is_finite():
        raise ChangeError(f"{name} must be finite")
    return number


def _where(entry, sequence):
    return f"audit entry at sequence {sequence}"


def _values(obj, label, where):
    """Net value per account of one audit snapshot: {"posted_on", "description", "splits": [{"account_id", "value"}]}.
    An empty object means no side (for example the after side of a delete). Several splits on one account are summed."""
    if obj == {}:
        return {}
    if not isinstance(obj, dict) or not isinstance(obj.get("splits"), list):
        raise ChangeError(f"{where}: {label} is missing")
    totals = {}
    for index, split in enumerate(obj["splits"], start=1):
        account = split.get("account_id") if isinstance(split, dict) else None
        if not isinstance(account, str) or not account:
            raise ChangeError(f"{where}: {label} split {index} has no account_id")
        totals[account] = totals.get(account, Decimal(0)) + _dec(split.get("value"), f"{where}: {label} value")
    return totals


def _timestamp_moment(text, where):
    if not isinstance(text, str):
        raise ChangeError(f"{where}: timestamp is missing")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ChangeError(f"{where}: timestamp is not an ISO timestamp") from None
    if moment.tzinfo is None:
        raise ChangeError(f"{where}: timestamp must include a UTC offset")
    return moment.astimezone(timezone.utc)


def _timestamp_date(text, where):
    return _timestamp_moment(text, where).date()


def _text(entry, key, where):
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ChangeError(f"{where}: {key} must be a non-empty string")
    return value


def verify_chain(entries, hasher=None):
    """Check that entries form an unbroken chain in stored order. Returns the number of entries.

    Sequences must run 1, 2, 3 ... and each previous_hash must equal the previous entry's hash. If a hasher is given
    (a callable taking an entry without its hash fields and returning the expected hash), each hash is recomputed.
    Without a hasher only linkage is checked; the hash contents are not verified here.
    """
    if entries is None:
        raise ChangeError("Change history is not available in this company file.")
    previous = None
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ChangeError(f"audit entry {index} is not a record")
        sequence = entry.get("sequence")
        where = f"audit entry at sequence {sequence!r}"
        if isinstance(sequence, bool) or sequence != index:
            raise ChangeError(f"sequence {index} is missing or out of order (found {sequence!r})")
        digest = entry.get("entry_hash")
        previous_hash = entry.get("previous_hash")
        if not isinstance(digest, str) or not digest:
            raise ChangeError(f"{where}: hash is missing")
        if not isinstance(previous_hash, str):
            raise ChangeError(f"{where}: previous_hash is missing")
        if previous is not None and previous_hash != previous:
            raise ChangeError(f"{where}: previous_hash does not match the hash of sequence {index - 1}")
        if hasher is not None:
            body = {k: v for k, v in entry.items() if k != "entry_hash"}
            if hasher(body) != digest:
                raise ChangeError(f"{where}: hash does not match the recorded content")
        previous = digest
    return len(entries)


def _bank_line_ids(entry, where):
    links = entry.get("linked_bank_lines")
    if links is None:
        return ()
    if not isinstance(links, list):
        raise ChangeError(f"{where}: linked bank lines must be a list")
    ids = []
    for link in links:
        if not isinstance(link, dict) or not isinstance(link.get("provider_id"), str) or not link["provider_id"]:
            raise ChangeError(f"{where}: a linked bank line has no provider_id")
        ids.append(link["provider_id"])
    return tuple(ids)


def _effects(entry, where):
    action = entry.get("action")
    before = _values(entry.get("before"), "before", where)
    if action == "delete":
        if entry.get("after") not in (None, {}):
            raise ChangeError(f"{where}: a delete must have no after side")
        after = {}
    elif action == "edit":
        if entry.get("after") is None:
            raise ChangeError(f"{where}: an edit must have after")
        after = _values(entry.get("after"), "after", where)
    else:
        raise ChangeError(f"{where}: action must be 'edit' or 'delete'")
    accounts = sorted(set(before) | set(after))
    return tuple(Effect(account, before.get(account, Decimal("0")) - after.get(account, Decimal("0")))
                 for account in accounts)


def reconciliation_changes(audit_entries, last_reconciled_on, statement_date, *, hasher=None,
                           last_reconciled_at=None):
    if hasher is None:
        from aera.audit_log import _hash_of as hasher
    """Every audit entry after the last reconciliation and on or before statement_date.

    When last_reconciled_at (UTC ISO-8601 with offset, the time the last reconciliation was saved) is given, an
    entry counts when its timestamp is strictly later than that instant, so a change made later the same UTC day
    is listed. Without it (older records) an entry counts when its UTC date is after last_reconciled_on (None for
    never). Entries after statement_date are never listed. The whole chain is verified first, so a broken history
    refuses the call. Returns ChangeLine tuples in sequence order.
    """
    verify_chain(audit_entries, hasher=hasher)
    try:
        end = date.fromisoformat(statement_date)
        start = date.fromisoformat(last_reconciled_on) if last_reconciled_on else None
    except (TypeError, ValueError):
        raise ChangeError("Dates must be YYYY-MM-DD.") from None
    cutoff = None
    if last_reconciled_at is not None:
        cutoff = _timestamp_moment(last_reconciled_at, "last reconciliation time")
    lines = []
    for entry in audit_entries:
        sequence = entry["sequence"]
        where = _where(entry, sequence)
        moment = _timestamp_moment(entry.get("timestamp"), where)
        day = moment.date()
        if cutoff is not None:
            if moment <= cutoff:
                continue
        elif start is not None and day <= start:
            continue
        if day > end:
            continue
        touched = entry.get("reconciled_touched")
        if not isinstance(touched, bool):
            raise ChangeError(f"{where}: reconciled_touched must be true or false")
        lines.append(ChangeLine(
            sequence=sequence,
            timestamp=entry["timestamp"],
            actor=_text(entry, "actor", where),
            command_id=_text(entry, "command_id", where),
            action=entry["action"],
            transaction_id=_text(entry, "transaction_id", where),
            reason=_text(entry, "reason", where),
            reconciled_touched=touched,
            effects=_effects(entry, where),
            bank_lines=_bank_line_ids(entry, where),
        ))
    return tuple(lines)


def beginning_balance(previous_ending, changes, account_id):
    """Adjusted beginning balance: previous ending plus the balance change of every reconciled-touching change.

    Balance change is after minus before, which is the negative of the effect. With no changes the adjustment
    is an explicit zero and no_changes is True, so the caller can say so.
    """
    previous = _dec(previous_ending, "previous_ending")
    reconciled = tuple(c for c in changes if c.reconciled_touched)
    adjustment = sum((-c.effect_on(account_id) for c in reconciled), Decimal("0"))
    return BeginningBalance(
        account_id=account_id,
        previous_ending=previous,
        adjustment=adjustment,
        adjusted=previous + adjustment,
        changes=tuple(changes),
        reconciled_changes=reconciled,
        no_changes=len(changes) == 0,
    )


def change_record(change, account_id):
    """JSON-ready form of one confirmed change, for the reconciliation record. Amounts are exact strings."""
    return {"sequence": change.sequence, "timestamp": change.timestamp, "actor": change.actor,
            "command_id": change.command_id, "action": change.action,
            "transaction_id": change.transaction_id, "reason": change.reason,
            "reconciled_touched": change.reconciled_touched,
            "bank_lines": list(change.bank_lines),
            "effect": str(change.effect_on(account_id))}
