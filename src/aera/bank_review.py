"""Banking review over saved bank-feed lines.

Sync stores lines in the company file (bank_lines group). Categorising and matching only change line status.
Posting goes through aera.import_posting.build_commands and aera.postings.post_and_record, which use the
engine boundary (CompanyService.post). Matching links a line to an entry that is already in the ledger and
creates nothing. Nothing here keeps a second ledger.

Reconciliation records the controlled-engine result in the existing ReconciliationHistory. It does not write
GnuCash's native reconcile flags: that is not wired in the native worker.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from aera.bank_lines import BankLineBook, BankLineError, empty_book
from aera.company_records import load_state, update_group
from aera.feeds import Consent, Credential, FeedError, sync_feed
from aera.simplefin import SimpleFinAdapter
from aera.imports import ImportRow
from aera.import_posting import ImportPostingError, ReviewedRow, build_commands
from aera.postings import post_and_record, read_postings
from aera.reconciliation import Item, ReconciliationHistory, reconcile
from aera.records_store import encode_records
from aera.storage import CompanyStore


class BankReviewError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def read_book(store):
    """Saved bank lines, or None when no feed was ever synced into this company file."""
    return load_state(store).get("bank_lines")


def sync_into_company(store, *, adapter, credential, consent, since, bank_account_id=None):
    """Fetch through the feed boundary and save new lines in one write. Re-running with the same lines adds
    nothing. Lines whose content changed under a known ID are counted for review and not applied."""
    state = load_state(store)
    known = state.get("feeds", {}).get("known", {})
    try:
        result = sync_feed(adapter, credential, consent, known, since)
    except FeedError as error:
        raise BankReviewError(f"Sync refused: {error}. Nothing was saved.") from error
    book = state.get("bank_lines") or empty_book()
    if bank_account_id:
        book = book.with_bank_account(bank_account_id)
    book, added = book.add_new(result.new)
    state["bank_lines"] = book
    state["feeds"] = {"known": dict(result.known)}
    store.save_records(encode_records(state))
    return {"fetched": len(result.new) + len(result.duplicates) + len(result.changed),
            "added": added, "duplicates": len(result.duplicates),
            "changed_needs_review": len(result.changed), "unmatched": book.unmatched_count()}


SIMPLEFIN_ENV = "AERA_SIMPLEFIN_ACCESS_URL"


def access_url_from_environment(environ):
    """The SimpleFIN access URL named by the environment, or None. Never stored by Aera."""
    value = (environ or {}).get(SIMPLEFIN_ENV, "")
    return value.strip() or None


def sync_simplefin(store, *, access_url, bank_account_id, since, granted_by, adapter=None):
    """Live SimpleFIN sync. The access URL is used for this call only and is not saved. Failures are raised
    as BankReviewError with the adapter's distinct message; nothing is saved on failure."""
    if not access_url or not access_url.strip():
        raise BankReviewError("No SimpleFIN access URL was given. Nothing was synced.")
    if not granted_by or not isinstance(granted_by, str):
        raise BankReviewError("The bank connection needs an owner name for consent. Nothing was synced.")
    consent = Consent("simplefin", granted_by, "read-transactions")
    credential = Credential("simplefin", access_url.strip())
    try:
        return sync_into_company(store, adapter=adapter or SimpleFinAdapter(), credential=credential,
                                 consent=consent, since=since, bank_account_id=bank_account_id)
    except FeedError as error:
        raise BankReviewError(str(error)) from None


def _book(store):
    book = read_book(store)
    if book is None:
        raise BankReviewError("No bank feed has been synced into this company file. Nothing was changed.")
    return book


def _save(store, book):
    update_group(store, "bank_lines", empty_book, lambda _old: (book, None))


def categorise(store, provider_id, account_id, known_accounts):
    book = _book(store)
    if account_id not in known_accounts:
        raise BankReviewError("Choose an account from the chart of accounts. Nothing was changed.")
    try:
        new = book.categorise(provider_id, account_id)
    except BankLineError as error:
        raise BankReviewError(f"{error}. Nothing was changed.") from None
    _save(store, new)


def match(store, provider_id, command_id):
    """Link a line to an existing saved entry with the same bank-account split, date and amount."""
    book = _book(store)
    try:
        item = book.line(provider_id)
    except BankLineError as error:
        raise BankReviewError(str(error)) from None
    if book.bank_account_id is None:
        raise BankReviewError("No bank account is chosen for this feed. Nothing was matched.")
    entry = next((p for p in read_postings(CompanyStore(store.path)) if p["command_id"] == command_id), None)
    if entry is None:
        raise BankReviewError("That entry is not in the saved postings. Nothing was matched.")
    if any(line.command_id == command_id for line in book.lines if line.provider_id != provider_id):
        raise BankReviewError("That entry is already matched to another line. Nothing was matched.")
    bank_splits = [Decimal(value) for account, value in entry["splits"] if account == book.bank_account_id]
    if not bank_splits:
        raise BankReviewError("That entry does not touch this feed's bank account. Nothing was matched.")
    if bank_splits[0] != item.amount or entry["posted_on"] != item.date:
        raise BankReviewError("That entry's date or bank amount differs from the line. Nothing was matched.")
    try:
        new = book.match(provider_id, command_id)
    except BankLineError as error:
        raise BankReviewError(f"{error}. Nothing was matched.") from None
    _save(store, new)


def post_line(store, service, provider_id, *, actor):
    """Post one categorised line through the engine boundary and record it. Returns the receipt."""
    book = _book(store)
    try:
        item = book.line(provider_id)
    except BankLineError as error:
        raise BankReviewError(str(error)) from None
    if book.bank_account_id is None:
        raise BankReviewError("No bank account is chosen for this feed. Nothing was posted.")
    if item.status != "categorised":
        raise BankReviewError(f"Line is {item.status}: choose an offset account first. Nothing was posted.")
    if service is None:
        raise BankReviewError("Posting needs the native GnuCash engine, which is not configured "
                              "(AERA_GNUCASH_PYTHON). Nothing was posted.")
    path = store.path
    metadata = CompanyStore(path).read().metadata
    position = next(i for i, line in enumerate(book.lines, start=1) if line.provider_id == provider_id)
    row = ImportRow(position, {"date": item.date, "payee": item.description,
                               "amount": format(item.amount, "f")}, item.fingerprint)
    batch_id = str(uuid5(NAMESPACE_URL, f"aera-bank-lines:{metadata['company_id']}"))
    try:
        (command,) = build_commands([ReviewedRow(row, "new", item.category_account_id)],
                                    metadata["company_id"], metadata.get("currency", "USD"),
                                    book.bank_account_id, batch_id)
    except ImportPostingError as error:
        raise BankReviewError(f"{error}. Nothing was posted.") from None
    try:
        receipt = post_and_record(service, path, command, actor=actor)
    except (ValueError, PermissionError) as error:
        raise BankReviewError(f"Posting refused: {error}. Nothing was posted.") from None
    current = _book(store)
    _save(store, current.mark_posted(provider_id, command.command_id))
    return receipt


def reconcile_native(store, service, *, statement_date, beginning, ending, actor):
    """Native reconciliation: the cleared lines' splits get GnuCash's reconcile flag and reconciled date.
    Cleared lines are posted or matched lines dated on or before the statement date and not cleared before.
    Refused (nothing written) unless the statement ties exactly. A retry of the same request is idempotent."""
    book = _book(store)
    if book.bank_account_id is None:
        raise BankReviewError("No bank account is chosen for this feed. Nothing was saved.")
    if service is None:
        raise BankReviewError("Native reconcile needs the GnuCash engine, which is not configured "
                              "(AERA_GNUCASH_PYTHON). Nothing was saved.")
    try:
        date.fromisoformat(statement_date)
        begin, end = Decimal(beginning), Decimal(ending)
    except (ValueError, InvalidOperation):
        raise BankReviewError("Statement date must be YYYY-MM-DD and balances must be decimals.") from None
    state = load_state(store)
    history = state.get("reconciliation") or ReconciliationHistory()
    cleared_before = {cid for record in history.records(book.bank_account_id) for cid in record.cleared_ids}
    cleared = [line for line in book.lines
               if line.status in ("posted", "matched") and line.date <= statement_date
               and line.provider_id not in cleared_before]
    if not cleared:
        raise BankReviewError("No cleared lines are waiting for this statement. Nothing was saved.")
    entries = {p["command_id"]: p for p in read_postings(store)}
    snapshot, native = service.inspect(store.path)
    transactions = {t["id"]: t for t in native.details["transactions"]}
    split_ids = []
    for line in cleared:
        entry = entries.get(line.command_id)
        if entry is None or not entry.get("native_transaction_id"):
            raise BankReviewError(f"Line {line.provider_id} is not linked to a native transaction. "
                                  "Nothing was saved.")
        transaction = transactions.get(entry["native_transaction_id"])
        bank = [s for s in (transaction or {}).get("splits", []) if s["account_id"] == book.bank_account_id]
        if len(bank) != 1:
            raise BankReviewError(f"Line {line.provider_id} has no single bank split natively. Nothing was saved.")
        value = Decimal(bank[0]["value"]["num"]) / Decimal(bank[0]["value"]["denom"])
        if value != line.amount:
            raise BankReviewError(f"Line {line.provider_id} differs from its native split. Nothing was saved.")
        split_ids.append(bank[0]["id"])
    ids = tuple(line.provider_id for line in cleared)
    command_id = str(uuid5(NAMESPACE_URL, "aera-native-recn:" + snapshot.metadata["company_id"] + ":"
                           + book.bank_account_id + ":" + statement_date + ":" + str(end) + ":" + str(begin)
                           + ":" + ",".join(sorted(split_ids))))
    try:
        receipt = service.reconcile_splits(store.path, command_id=command_id, account_id=book.bank_account_id,
                                           split_ids=split_ids, statement_date=statement_date,
                                           beginning=str(begin), ending=str(end),
                                           expected_generation=snapshot.generation, actor=actor, approved=True)
    except (ValueError, PermissionError) as error:
        raise BankReviewError(f"Native reconcile refused: {error}") from None
    update_group(store, "reconciliation", ReconciliationHistory,
                 lambda h: (h, h.record(book.bank_account_id, statement_date, end, Decimal(0), ids)))
    return {"cleared": len(ids), "statement_date": statement_date, "difference": Decimal(0),
            "generation": receipt.generation}


def reconcile_account(store, statement_date, beginning, ending):
    """Controlled-engine reconciliation: cleared lines are posted or matched lines dated on or before the
    statement date and not already cleared by an earlier record. Saved only when the difference is zero."""
    book = _book(store)
    if book.bank_account_id is None:
        raise BankReviewError("No bank account is chosen for this feed. Nothing was saved.")
    try:
        date.fromisoformat(statement_date)
        begin, end = Decimal(beginning), Decimal(ending)
    except (ValueError, InvalidOperation):
        raise BankReviewError("Statement date must be YYYY-MM-DD and balances must be decimals.") from None
    history = load_state(store).get("reconciliation") or ReconciliationHistory()
    cleared_before = {cid for record in history.records(book.bank_account_id) for cid in record.cleared_ids}
    cleared = [line for line in book.lines
               if line.status in ("posted", "matched") and line.date <= statement_date
               and line.provider_id not in cleared_before]
    result = reconcile(begin, end, [Item(line.provider_id, line.amount) for line in cleared])
    if not result.balanced:
        raise BankReviewError(f"Difference {result.difference}: the statement does not tie. "
                              "Nothing was saved.")
    ids = tuple(line.provider_id for line in cleared)
    return update_group(store, "reconciliation", ReconciliationHistory,
                        lambda h: (h, h.record(book.bank_account_id, statement_date, end, result.difference, ids)))
