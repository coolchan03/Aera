"""Reconcile any bank or card account against a paper statement, by ticking the entries in the ledger.

Needs no bank feed. It shares the saved history with the feed's reconciliation (aera.bank_review): an entry that came
from a feed line is recorded under that line's ID, any other under "entry:" and its command ID, so neither route can
clear the same entry twice. Amounts here carry the ledger's sign: money in is positive."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

from aera import bank_review, security
from aera.company_records import load_state, update_group
from aera.postings import read_postings
from aera.reconciliation import ReconciliationHistory
from aera.reconciliation_changes import ChangeError, beginning_balance, change_record, reconciliation_changes
from aera.storage import CompanyStore

ENTRY = "entry:"


class StatementError(ValueError):
    pass


@dataclass(frozen=True)
class Open:
    """An entry not cleared yet. split_ids are its splits on the account being reconciled."""
    entry_id: str
    clear_id: str
    posted_on: str
    description: str
    amount: Decimal
    split_ids: tuple


@dataclass(frozen=True)
class Statement:
    account_id: str
    last_date: str  # "" when this account was never reconciled
    previous_ending: Decimal
    beginning: Decimal  # previous ending plus changes made since to entries already reconciled
    changes: tuple
    items: tuple


def _value(split):
    return Decimal(split["value"]["num"]) / Decimal(split["value"]["denom"])


def _line_ids(state, account_id):
    """{command id: feed line id} for the lines of this account's feed."""
    book = state.get("bank_lines")
    if book is None or book.bank_account_id != account_id:
        return {}
    return {line.command_id: line.provider_id for line in book.lines if line.command_id}


def read(store, service, account_id, day):
    """What is open on the account up to the statement date, and the balance the statement should begin with."""
    try:
        date.fromisoformat(day)
    except (TypeError, ValueError):
        raise StatementError("Give the statement date as YYYY-MM-DD.") from None
    state = load_state(store)
    history = state.get("reconciliation") or ReconciliationHistory()
    latest = history.latest(account_id)
    if latest is not None and day <= latest.statement_date:
        raise StatementError(f"This account is already reconciled through {latest.statement_date}. Give a later "
                             "statement date, or undo that reconciliation first.")
    _snapshot, native = service.inspect(store.path)
    lines = _line_ids(state, account_id)
    recorded = {i for r in history.records(account_id) for i in r.cleared_ids}
    postings = {p["native_transaction_id"]: p for p in state.get("postings") or [] if p.get("native_transaction_id")}
    ids = {p["command_id"] for p in postings.values()}
    found, marked = {}, Decimal("0")
    for transaction in native.details["transactions"]:
        splits = [s for s in transaction["splits"] if s["account_id"] == account_id]
        if not splits:
            continue
        posting = postings.get(transaction["id"])
        command = posting["command_id"] if posting else transaction["id"]
        clear_id = lines.get(command, ENTRY + command)
        amount = sum(map(_value, splits), Decimal("0"))
        done = all(s["reconcile"] == "y" for s in splits)
        # Marked on this very date but not in the history: a reconciliation that stopped halfway is finished here.
        if clear_id in recorded or (done and not all(s["reconciled_at"][:10] == day for s in splits)):
            marked += amount
        elif transaction["posted_on"] <= day:
            found[command] = Open(command, clear_id, transaction["posted_on"], transaction["description"], amount,
                                  tuple(sorted(s["id"] for s in splits)))
    for command in list(found):
        reversal = _reversal(command)
        if command in ids and reversal in found:  # a voided entry and its reversal never reach a statement
            del found[command], found[reversal]
    items = tuple(sorted(found.values(), key=lambda i: (i.posted_on, i.entry_id)))
    if latest is None:
        return Statement(account_id, "", marked, marked, (), items)
    entries = bank_review.saved_audit_entries(store)
    if entries is None:
        raise StatementError("The change history of this company file cannot be read, so the beginning balance "
                             "cannot be checked.")
    try:
        changes = reconciliation_changes(entries, latest.statement_date, max(day, bank_review._utc_today()),
                                         last_reconciled_at=latest.reconciled_at)
    except ChangeError as error:
        raise StatementError(f"The change history cannot be verified: {error}.") from None
    balance = beginning_balance(latest.ending_balance, changes, account_id)
    return Statement(account_id, latest.statement_date, latest.ending_balance, balance.adjusted, balance.changes, items)


def _reversal(command):
    try:
        return str(uuid5(UUID(command), "reversal"))
    except ValueError:
        return ""


def finish(path, service, account_id, day, ending, entry_ids, *, actor):
    """Mark the ticked entries reconciled and record the statement. Refused unless it ties exactly."""
    security.permit(path, "reconcile")
    store = CompanyStore(path)
    statement = read(store, service, account_id, day)
    open_items = {i.entry_id: i for i in statement.items}
    if len(set(entry_ids)) != len(entry_ids) or any(i not in open_items for i in entry_ids):
        raise StatementError("An entry is listed twice, was cleared already or is no longer in the ledger. "
                             "Load the entries again.")
    cleared = [open_items[i] for i in entry_ids]
    difference = ending - statement.beginning - sum((i.amount for i in cleared), Decimal("0"))
    if difference:
        raise StatementError(f"The statement is off by {difference:.2f}. Nothing was saved.")
    splits = sorted(s for i in cleared for s in i.split_ids)
    if splits:
        snapshot = store.read()
        undone = bank_review._undone(store, account_id)
        command = str(uuid5(NAMESPACE_URL, ":".join(["aera-statement-recn", snapshot.metadata["company_id"], account_id,
                                                     day, str(ending), str(undone), *splits])))
        try:
            service.reconcile_splits(path, command_id=command, account_id=account_id, split_ids=splits,
                                     statement_date=day, beginning=str(statement.beginning), ending=str(ending),
                                     expected_generation=snapshot.generation, actor=actor, approved=True)
        except (ValueError, PermissionError) as error:
            raise StatementError(f"The ledger refused this reconciliation: {error}") from None
    update_group(store, "reconciliation", ReconciliationHistory, lambda h: (h, h.record(
        account_id, day, ending, Decimal("0"), tuple(i.clear_id for i in cleared),
        adjusted_beginning=statement.beginning, beginning=statement.previous_ending,
        changes=[change_record(c, account_id) for c in statement.changes], reconciled_at=bank_review._utc_now())))
    return len(cleared)


def report_lines(state, account_id):
    """The account's ledger entries in the form the reconciliation report reads."""
    from types import SimpleNamespace
    lines, out = _line_ids(state, account_id), []
    for p in state.get("postings") or []:
        splits = [Decimal(v) for a, v in p["splits"] if a == account_id]
        if splits:
            out.append(SimpleNamespace(provider_id=lines.get(p["command_id"], ENTRY + p["command_id"]),
                                       date=p["posted_on"], description=p["description"],
                                       amount=sum(splits, Decimal("0"))))
    ids = {line.provider_id for line in out}
    voided = {i for i in ids if i.startswith(ENTRY) and ENTRY + _reversal(i[len(ENTRY):]) in ids}
    voided |= {ENTRY + _reversal(i[len(ENTRY):]) for i in voided}
    return [line for line in out if line.provider_id not in voided]
