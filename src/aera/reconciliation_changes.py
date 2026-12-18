"""Changes to posted transactions since the last reconciliation.

Pure exact-Decimal logic over audit entries (the append-only, hash-chained "audit" records group). Entry fields:
sequence, timestamp_utc, actor, command_id, action ("edit" or "delete"), transaction_id, before, after, reason,
touched_reconciled, hash, prev_hash. Refuses rather than guessing: a missing or unverifiable history raises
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
    timestamp_utc: str
    actor: str
    command_id: str
    action: str
    transaction_id: str
    reason: str
    touched_reconciled: bool
    effects: tuple  # of Effect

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
    """accounts and values of one side of a change: values parallel to accounts, or a mapping by account."""
    if not isinstance(obj, dict):
        raise ChangeError(f"{where}: {label} is missing")
    accounts = obj.get("accounts")
    values = obj.get("values")
    if not isinstance(accounts, list) or not all(isinstance(a, str) and a for a in accounts):
        raise ChangeError(f"{where}: {label}.accounts must be a list of account ids")
    if isinstance(values, dict):
        if set(values) != set(accounts):
            raise ChangeError(f"{where}: {label}.values must have one value per account")
        pairs = [(a, values[a]) for a in accounts]
    elif isinstance(values, list) and len(values) == len(accounts):
        pairs = list(zip(accounts, values))
    else:
        raise ChangeError(f"{where}: {label}.values must have one value per account")
    if len(set(accounts)) != len(accounts):
        raise ChangeError(f"{where}: {label} lists an account twice")
    return {account: _dec(value, f"{where}: {label} value") for account, value in pairs}


def _timestamp_date(text, where):
    if not isinstance(text, str):
        raise ChangeError(f"{where}: timestamp_utc is missing")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ChangeError(f"{where}: timestamp_utc is not an ISO timestamp") from None
    if moment.tzinfo is None:
        raise ChangeError(f"{where}: timestamp_utc must include a UTC offset")
    return moment.astimezone(timezone.utc).date()


def _text(entry, key, where):
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ChangeError(f"{where}: {key} must be a non-empty string")
    return value


def verify_chain(entries, hasher=None):
    """Check that entries form an unbroken chain in stored order. Returns the number of entries.

    Sequences must run 1, 2, 3 ... and each prev_hash must equal the previous entry's hash. If a hasher is given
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
        digest = entry.get("hash")
        prev_hash = entry.get("prev_hash")
        if not isinstance(digest, str) or not digest:
            raise ChangeError(f"{where}: hash is missing")
        if not isinstance(prev_hash, str):
            raise ChangeError(f"{where}: prev_hash is missing")
        if previous is not None and prev_hash != previous:
            raise ChangeError(f"{where}: prev_hash does not match the hash of sequence {index - 1}")
        if hasher is not None:
            body = {k: v for k, v in entry.items() if k not in ("hash", "prev_hash")}
            if hasher(body) != digest:
                raise ChangeError(f"{where}: hash does not match the recorded content")
        previous = digest
    return len(entries)


def _effects(entry, where):
    action = entry.get("action")
    before = _values(entry.get("before"), "before", where)
    if action == "delete":
        if entry.get("after") is not None:
            raise ChangeError(f"{where}: a delete must have after set to null")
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


def reconciliation_changes(audit_entries, last_reconciled_on, statement_date, *, hasher=None):
    """Every audit entry dated after last_reconciled_on (None for never) and on or before statement_date.

    Dates are the UTC date of timestamp_utc. The whole chain is verified first, so a broken history
    refuses the call. Returns ChangeLine tuples in sequence order.
    """
    verify_chain(audit_entries, hasher=hasher)
    try:
        end = date.fromisoformat(statement_date)
        start = date.fromisoformat(last_reconciled_on) if last_reconciled_on else None
    except (TypeError, ValueError):
        raise ChangeError("Dates must be YYYY-MM-DD.") from None
    lines = []
    for entry in audit_entries:
        sequence = entry["sequence"]
        where = _where(entry, sequence)
        day = _timestamp_date(entry.get("timestamp_utc"), where)
        if start is not None and day <= start:
            continue
        if day > end:
            continue
        touched = entry.get("touched_reconciled")
        if not isinstance(touched, bool):
            raise ChangeError(f"{where}: touched_reconciled must be true or false")
        lines.append(ChangeLine(
            sequence=sequence,
            timestamp_utc=entry["timestamp_utc"],
            actor=_text(entry, "actor", where),
            command_id=_text(entry, "command_id", where),
            action=entry["action"],
            transaction_id=_text(entry, "transaction_id", where),
            reason=_text(entry, "reason", where),
            touched_reconciled=touched,
            effects=_effects(entry, where),
        ))
    return tuple(lines)


def beginning_balance(previous_ending, changes, account_id):
    """Adjusted beginning balance: previous ending plus the balance change of every reconciled-touching change.

    Balance change is after minus before, which is the negative of the effect. With no changes the adjustment
    is an explicit zero and no_changes is True, so the caller can say so.
    """
    previous = _dec(previous_ending, "previous_ending")
    reconciled = tuple(c for c in changes if c.touched_reconciled)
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
    return {"sequence": change.sequence, "timestamp_utc": change.timestamp_utc, "actor": change.actor,
            "command_id": change.command_id, "action": change.action,
            "transaction_id": change.transaction_id, "reason": change.reason,
            "touched_reconciled": change.touched_reconciled,
            "effect": str(change.effect_on(account_id))}
