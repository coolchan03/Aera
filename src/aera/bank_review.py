"""Banking review over saved bank-feed lines.

Sync stores lines in the company file (bank_lines group). Categorising and matching only change line status.
Posting goes through aera.import_posting.build_commands and aera.postings.post_and_record, which use the
engine boundary (CompanyService.post). Matching links a line to an entry that is already in the ledger and
creates nothing. Nothing here keeps a second ledger.

Reconciliation records the controlled-engine result in the existing ReconciliationHistory. It does not write
GnuCash's native reconcile flags: that is not wired in the native worker.
"""
from aera import amounts
import os
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import UUID, NAMESPACE_URL, uuid5

from aera import list_status, security
from aera.bank_lines import BankLineBook, BankLineError, empty_book
from aera.company_records import load_state, update_group
from aera.feeds import Consent, Credential, FeedError, sync_feed
from aera.simplefin import SimpleFinAdapter, SimpleFinAuthError, redaction_values, sanitize_text
from aera.simplefin_store import SimpleFinStoreError, for_company, resolve_access_url
from aera.imports import ImportRow
from aera.import_posting import ImportPostingError, ReviewedRow, build_commands
from aera.postings import post_and_record, read_postings
from aera.reconciliation import Item, ReconciliationHistory, reconcile
from aera.reconciliation_changes import ChangeError, beginning_balance, change_record, reconciliation_changes
from aera.records_store import encode_records
from aera.storage import CompanyStore


class BankReviewError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _utc_now():
    """The moment a reconciliation is saved, with microseconds and a UTC offset. Changes later than this are
    the ones the next reconciliation must list."""
    return datetime.now(timezone.utc).isoformat()


def read_book(store):
    """Saved bank lines, or None when no feed was ever synced into this company file."""
    return load_state(store).get("bank_lines")


class _Reversed:
    """An adapter whose amounts are negated: some card issuers list charges as positive."""

    def __init__(self, adapter):
        self.adapter = adapter

    def fetch(self, credential, since):
        return [replace(t, amount=-t.amount) for t in self.adapter.fetch(credential, since)]


def reverse_signs(store):
    """Negate saved lines that are not in the books yet and remember the choice for later imports."""
    security.permit(store.path, "records")
    state = load_state(store)
    book, changed = _book(store).reverse_signs()
    if not changed:
        raise BankReviewError("Every line is already in the books, so no sign was changed.")
    feeds = dict(state.get("feeds") or {})
    known = dict(feeds.get("known", {}))
    known.update({line.provider_id: line.fingerprint for line in book.lines if line.provider_id in changed})
    feeds["known"] = known
    state["bank_lines"], state["feeds"] = book, feeds
    store.save_records(encode_records(state))
    list_status.remember_reversed_import(store, book.bank_account_id,
                                         not list_status.reversed_import(store, book.bank_account_id))
    return len(changed)


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sync_entry(previous, *, ok, now, error=None, counts=None, since=None, bank_account_id=None, secret=None):
    """A feeds.last_sync record: last attempt, last successful counts and a sanitized error. No secrets."""
    previous = previous if isinstance(previous, dict) else {}
    clean_error = None
    if not ok:
        clean_error = sanitize_text(error, *redaction_values(secret), limit=400) or "SimpleFIN sync failed."
    return {"provider": "simplefin", "ok": bool(ok), "last_attempt_at": now,
            "last_success_at": now if ok else previous.get("last_success_at"),
            "last_success": dict(counts) if ok and counts else previous.get("last_success"),
            "error": clean_error, "since": since, "bank_account_id": bank_account_id}


def _record_sync_failure(store, *, credential, error, since, bank_account_id):
    """Remember a failed SimpleFIN attempt without touching bank lines or known fingerprints."""
    secret = credential.reveal() if hasattr(credential, "reveal") else None

    def mutate(current):
        feeds = dict(current) if isinstance(current, dict) else {}
        entry = _sync_entry(feeds.get("last_sync"), ok=False, now=_now_iso(), error=error, since=since,
                            bank_account_id=bank_account_id, secret=secret)
        feeds["last_sync"] = entry
        return feeds, entry

    return update_group(store, "feeds", dict, mutate)


def sync_into_company(store, *, adapter, credential, consent, since, bank_account_id=None):
    """Fetch through the feed boundary and save new lines in one write. Re-running with the same lines adds
    nothing. Lines whose content changed under a known ID are counted for review and not applied. A failed
    SimpleFIN fetch keeps the saved lines, known fingerprints and last successful counts; only the failure
    summary is recorded (no secret)."""
    security.permit(store.path, "records")
    state = load_state(store)
    if bank_account_id and bank_account_id in list_status.inactive(store, "accounts"):
        raise BankReviewError("That bank account is inactive. Make it active first. Nothing was imported.")
    if bank_account_id and list_status.reversed_import(store, bank_account_id):
        adapter = _Reversed(adapter)
    known = state.get("feeds", {}).get("known", {})
    try:
        result = sync_feed(adapter, credential, consent, known, since)
    except FeedError as error:
        if getattr(credential, "provider", None) == "simplefin":
            try:
                _record_sync_failure(store, credential=credential, error=str(error), since=since,
                                     bank_account_id=bank_account_id)
            except Exception:
                pass  # the sync failure is the error to report; never mask it with a status write
        reason = str(error).rstrip(". ").removesuffix(". Nothing was saved")
        raise BankReviewError(f"Sync refused: {reason}. Nothing was saved.") from error
    book = state.get("bank_lines") or empty_book()
    if bank_account_id:
        book = book.with_bank_account(bank_account_id)
    book, added = book.add_new(result.new)
    counts = {"fetched": len(result.new) + len(result.duplicates) + len(result.changed),
              "added": added, "duplicates": len(result.duplicates),
              "changed_needs_review": len(result.changed), "unmatched": book.unmatched_count()}
    feeds = dict(state.get("feeds") or {})
    feeds["known"] = dict(result.known)
    if getattr(credential, "provider", None) == "simplefin":
        secret = credential.reveal() if hasattr(credential, "reveal") else None
        feeds["last_sync"] = _sync_entry(feeds.get("last_sync"), ok=True, now=_now_iso(), counts=counts,
                                         since=since, bank_account_id=bank_account_id, secret=secret)
    state["bank_lines"] = book
    state["feeds"] = feeds
    store.save_records(encode_records(state))
    return counts


SIMPLEFIN_ENV = "AERA_SIMPLEFIN_ACCESS_URL"


def access_url_from_environment(environ):
    """The SimpleFIN access URL named by the environment, or None. Never stored by Aera."""
    value = (environ or {}).get(SIMPLEFIN_ENV, "")
    return value.strip() or None


def simplefin_last_sync(store):
    """The last SimpleFIN attempt and last successful counts saved in this company file, or None."""
    feeds = load_state(store).get("feeds")
    if not isinstance(feeds, dict):
        return None
    entry = feeds.get("last_sync")
    return dict(entry) if isinstance(entry, dict) else None


def simplefin_connection_status(store, *, credential_store=None, environ=None):
    """Public status for a screen: machine-local credential state and last company sync. Never a secret."""
    local = credential_store or for_company(store.path, environ=environ)
    return {"credential": local.status(), "last_sync": simplefin_last_sync(store)}


def sync_simplefin(store, *, access_url=None, bank_account_id, since, granted_by, adapter=None,
                   credential_store=None):
    """Live SimpleFIN sync. When access_url is None it is resolved from AERA_SIMPLEFIN_ACCESS_URL and then
    from the machine-local credential store. An explicit URL is used for this call only and is never saved.
    The access URL is never written to the company file. Failures are raised as BankReviewError with the
    adapter's distinct message; the failure summary is saved without secrets and saved lines stay intact."""
    if not granted_by or not isinstance(granted_by, str):
        raise BankReviewError("The bank connection needs an owner name for consent. Nothing was synced.")
    explicit = access_url is not None and (not isinstance(access_url, str) or bool(access_url.strip()))
    security.permit(store.path, "reconcile" if explicit else "records")
    local_store = credential_store or for_company(store.path)
    source = "given"
    if access_url is None:
        try:
            access_url, source = resolve_access_url(os.environ, local_store)
        except SimpleFinStoreError as error:
            raise BankReviewError(f"{error} Nothing was synced.") from None
        if not access_url:
            raise BankReviewError("No SimpleFIN access URL was given. Nothing was synced.")
    elif not isinstance(access_url, str) or not access_url.strip():
        raise BankReviewError("No SimpleFIN access URL was given. Nothing was synced.")
    consent = Consent("simplefin", granted_by, "read-transactions")
    credential = Credential("simplefin", access_url.strip())
    try:
        counts = sync_into_company(store, adapter=adapter or SimpleFinAdapter(), credential=credential,
                                   consent=consent, since=since, bank_account_id=bank_account_id)
    except BankReviewError as error:
        if source == "store" and isinstance(error.__cause__, SimpleFinAuthError):
            try:
                local_store.mark_needs_relink(str(error.__cause__))
            except Exception:
                pass
        raise
    if source == "store":
        try:
            local_store.mark_ok()
        except Exception:
            pass
    return counts


def _book(store):
    book = read_book(store)
    if book is None:
        raise BankReviewError("No bank feed has been synced into this company file. Nothing was changed.")
    return book


def _save(store, book):
    update_group(store, "bank_lines", empty_book, lambda _old: (book, None))


def categorise(store, provider_id, account_id, known_accounts):
    security.permit(store.path, "records")
    book = _book(store)
    if account_id in list_status.inactive(store, "accounts"):
        raise BankReviewError("That account is inactive. Choose another or make it active. Nothing was changed.")
    if account_id not in known_accounts:
        raise BankReviewError("Choose an account from the chart of accounts. Nothing was changed.")
    try:
        new = book.categorise(provider_id, account_id)
    except BankLineError as error:
        raise BankReviewError(f"{error}. Nothing was changed.") from None
    _save(store, new)


def edit_line(store, provider_id, *, date=None, amount=None, description=None):
    """Correct the date, amount or description of one line still to review. Returns the saved line as a dict.

    Only unmatched or categorised lines can be edited. Nothing is posted and no ledger entry changes.
    """
    security.permit(store.path, "records")
    book = _book(store)
    try:
        new = book.edit_line(provider_id, date=date, amount=amount, description=description)
    except BankLineError as error:
        raise BankReviewError(f"{error}. Nothing was changed.") from None
    _save(store, new)
    line = new.line(provider_id)
    return {"provider_id": line.provider_id, "date": line.date, "amount": format(line.amount, "f"),
            "description": line.description, "fingerprint": line.fingerprint, "status": line.status,
            "category_account_id": line.category_account_id, "command_id": line.command_id}


def set_excluded(store, provider_ids, excluded):
    """Exclude several lines, or bring them back, in one write."""
    security.permit(store.path, "records")
    book = _book(store)
    for provider_id in provider_ids:
        try:
            book = book.exclude(provider_id) if excluded else book.restore(provider_id)
        except BankLineError as error:
            raise BankReviewError(f"{error}. Nothing was changed.") from None
    _save(store, book)
    return len(provider_ids)


def match(store, provider_id, command_id):
    """Link a line to an existing saved entry with the same bank-account split, date and amount."""
    security.permit(store.path, "records")
    book = _book(store)
    try:
        item = book.line(provider_id)
    except BankLineError as error:
        raise BankReviewError(str(error)) from None
    if book.bank_account_id is None:
        raise BankReviewError("No bank account is chosen for this feed. Nothing was matched.")
    postings = read_postings(CompanyStore(store.path))
    entry = next((p for p in postings if p["command_id"] == command_id), None)
    if entry is None:
        raise BankReviewError("That entry is not in the saved postings. Nothing was matched.")
    if str(uuid5(UUID(command_id), "reversal")) in {p["command_id"] for p in postings}:
        raise BankReviewError("That entry was voided. Nothing was matched.")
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


def unmatch(store, provider_id):
    """Undo a match. The entry stays in the books; only the link to the bank line is removed."""
    security.permit(store.path, "records")
    book = _book(store)
    try:
        item = book.line(provider_id)
    except BankLineError as error:
        raise BankReviewError(str(error)) from None
    if item.status == "posted":
        raise BankReviewError("This line's entry was made from it. Void the entry to review the line again. "
                              "Nothing was changed.")
    if item.status != "matched":
        raise BankReviewError("Only a matched line can be unmatched. Nothing was changed.")
    history = load_state(store).get("reconciliation") or ReconciliationHistory()
    if any(provider_id in r.cleared_ids for r in history.records(book.bank_account_id)):
        raise BankReviewError("This line was cleared in a reconciliation and stays matched. Nothing was changed.")
    _save(store, book.release(provider_id))


def release_dead_entries(store, deleted=()):
    """Put back under review the lines whose entry was voided or deleted, so they can be entered again. Lines
    already cleared in a reconciliation stay as they are. Returns how many were released."""
    book = read_book(store)
    if book is None:
        return 0
    saved = {p["command_id"] for p in read_postings(CompanyStore(store.path))}
    history = load_state(store).get("reconciliation") or ReconciliationHistory()
    cleared = {i for r in history.records(book.bank_account_id) for i in r.cleared_ids} if book.bank_account_id else set()

    def dead(command_id):
        return command_id in deleted or str(uuid5(UUID(command_id), "reversal")) in saved
    gone = [line.provider_id for line in book.lines
            if line.command_id and line.status in ("matched", "posted") and line.provider_id not in cleared
            and dead(line.command_id)]
    for provider_id in gone:
        book = book.release(provider_id)
    if gone:
        # A line entered again needs a new entry ID, or the old receipt answers and nothing is posted.
        update_group(store, "bank_line_releases", dict, lambda current: (
            {**current, **{i: current.get(i, 0) + 1 for i in gone}}, None))
        _save(store, book)
    return len(gone)


def post_line(store, service, provider_id, *, actor):
    """Post one categorised line through the engine boundary and record it. Returns the receipt."""
    security.permit(store.path, "post")
    book = _book(store)
    try:
        item = book.line(provider_id)
    except BankLineError as error:
        raise BankReviewError(str(error)) from None
    if book.bank_account_id is None:
        raise BankReviewError("No bank account is chosen for this feed. Nothing was posted.")
    if item.status == "unmatched":
        raise BankReviewError("Line is unmatched: choose an offset account first. Nothing was posted.")
    if item.status != "categorised":
        raise BankReviewError(f"This line is already {item.status}. Nothing was posted.")
    if item.category_account_id == book.bank_account_id:
        raise BankReviewError("This line is filed under the bank account it came from, which would change nothing. "
                              "Choose another account. Nothing was posted.")
    if service is None:
        raise BankReviewError("Posting needs the native GnuCash engine, which is not configured "
                              "(AERA_GNUCASH_PYTHON). Nothing was posted.")
    path = store.path
    metadata = CompanyStore(path).read().metadata
    position = next(i for i, line in enumerate(book.lines, start=1) if line.provider_id == provider_id)
    row = ImportRow(position, {"date": item.date, "payee": item.description,
                               "amount": format(item.amount, "f")}, item.fingerprint)
    again = (load_state(CompanyStore(path)).get("bank_line_releases") or {}).get(provider_id)
    batch_id = str(uuid5(NAMESPACE_URL, f"aera-bank-lines:{metadata['company_id']}"
                         + (f":{provider_id}:{again}" if again else "")))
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


def possible_duplicates(book):
    """Groups of saved lines with the same date, amount and description but different bank IDs. They are only
    candidates: two identical purchases on one day are real, so nothing is removed."""
    groups = {}
    for line in book.lines:
        key = (line.date, line.amount, " ".join(line.description.lower().split()))
        groups.setdefault(key, []).append(line)
    return [tuple(lines) for lines in groups.values() if len(lines) > 1]


def post_net_of_fee(store, service, provider_id, *, gross, clearing_account, fee_account, actor):
    """Match a deposit that arrived less a merchant fee: debit the bank the line amount and the fee account the
    fee, and credit the clearing account (undeposited funds) the gross. Sales are not touched."""
    from aera.models import PostingCommand, SplitInput
    from aera.postings import post_and_record
    security.permit(store.path, "post")
    book = _book(store)
    try:
        item = book.line(provider_id)
    except BankLineError as error:
        raise BankReviewError(str(error)) from None
    refuse = lambda text: BankReviewError(f"{text} Nothing was posted.")
    if book.bank_account_id is None:
        raise refuse("No bank account is chosen for this feed.")
    if item.status not in ("unmatched", "categorised"):
        raise refuse(f"Line is {item.status}.")
    try:
        total = Decimal(amounts.plain(gross))
        fee = total - item.amount
        if not total.is_finite() or item.amount <= 0 or fee <= 0 or total != total.quantize(Decimal("0.01")):
            raise refuse("Give the gross receipts, more than the deposit on this line, in cents.")
    except ArithmeticError:
        raise refuse(f"{gross!r} is not an amount.") from None
    if len({book.bank_account_id, clearing_account, fee_account}) != 3:
        raise refuse("The bank, clearing and fee accounts must be three different accounts.")
    if service is None:
        raise refuse("Posting needs the native GnuCash engine, which is not configured (AERA_GNUCASH_PYTHON).")
    metadata = CompanyStore(store.path).read().metadata
    command = PostingCommand(
        str(uuid5(NAMESPACE_URL, f"aera-bank-net:{metadata['company_id']}:{provider_id}")), metadata["company_id"],
        item.date, metadata.get("currency", "USD"), item.description or "Deposit net of fee",
        (SplitInput(book.bank_account_id, format(item.amount, ".2f")), SplitInput(fee_account, format(fee, ".2f")),
         SplitInput(clearing_account, format(-total, ".2f"))), kind="document")
    try:
        receipt = post_and_record(service, store.path, command, actor=actor)
    except (ValueError, PermissionError) as error:
        raise refuse(f"Posting refused: {error}.") from None
    _save(store, _book(store).match(provider_id, command.command_id))
    return receipt


def reverse_import(store, service, import_id, *, reversal_date, reason, actor):
    """Reverse every posting made from the lines of one imported file, each with a reversing entry dated
    reversal_date. Lines matched to entries made elsewhere are left alone and listed. Reversal IDs come from
    the originals, so a run stopped part way can be run again with the same date and reason. The import log keeps the reason and the entries."""
    from aera.company_records import update_group
    from aera.import_posting import ImportPostingError, reverse_batch
    from aera.models import PostingCommand, SplitInput
    from aera.postings import post_and_record
    security.permit(store.path, "post")
    imports = load_state(store).get("bank_imports") or []
    record = next((r for r in imports if r.get("import_id") == import_id), None)
    if record is None:
        raise BankReviewError("That import is not in this company. Nothing was reversed.")
    if record.get("reversal"):
        raise BankReviewError(f"That import was already reversed on {record['reversal']['reversed_on']}. "
                              "Nothing more was reversed.")
    if service is None:
        raise BankReviewError("Reversing needs the native GnuCash engine, which is not configured "
                              "(AERA_GNUCASH_PYTHON). Nothing was reversed.")
    book = _book(store)
    lines = {line.provider_id: line for line in book.lines}
    saved = {p["command_id"]: p for p in read_postings(CompanyStore(store.path))}
    metadata = CompanyStore(store.path).read().metadata
    originals, skipped = [], []
    for provider_id in record["provider_ids"]:
        line = lines.get(provider_id)
        if line is None or line.status != "posted":
            if line is not None and line.status == "matched":
                skipped.append(provider_id)
            continue
        entry = saved.get(line.command_id)
        if entry is None:
            raise BankReviewError(f"The entry for line {provider_id} is not in the saved postings. Nothing more "
                                  "was reversed.")
        originals.append(PostingCommand(entry["command_id"], metadata["company_id"], entry["posted_on"],
                                        metadata.get("currency", "USD"), entry["description"],
                                        tuple(SplitInput(account, value) for account, value in entry["splits"])))
    try:
        reversals = reverse_batch(originals, reversal_date, reason)
    except ImportPostingError as error:
        raise BankReviewError(f"{error}. Nothing was reversed.") from None
    for command in reversals:
        try:
            post_and_record(service, store.path, command, actor=actor)
        except (ValueError, PermissionError) as error:
            raise BankReviewError(f"Reversal refused: {error}. Entries before it were reversed; run it again "
                                  "with the same date and reason to finish.") from None
    result = {"reversed_on": reversal_date, "reason": reason.strip(), "actor": actor,
              "command_ids": [c.command_id for c in reversals], "matched_lines_left": skipped}

    def mutate(current):
        rows = list(current)
        index = next(i for i, r in enumerate(rows) if r.get("import_id") == import_id)
        rows[index] = {**rows[index], "reversal": result}
        return rows, result

    return update_group(store, "bank_imports", list, mutate)


def saved_audit_entries(store):
    """Saved audit entries (the "audit" records group). A new company saves an empty group. A file with no group
    counts as "no changes" only when its event history shows no edit or delete of a posted transaction; otherwise,
    or when that history cannot be read, None is returned and the caller refuses."""
    entries = load_state(store).get("audit")
    if entries is not None:
        return entries
    return [] if _no_edit_history(store) else None


def _no_edit_history(store):
    """True only when the company's event history readably shows no transaction edit or delete (fail closed)."""
    try:
        events = store.audit_events()
    except Exception:
        return False
    return not any(str(event.get("action", "")).startswith("transaction.") for event in events)


@dataclass(frozen=True)
class ReconciliationPreview:
    """What the user must see and confirm before a reconciliation is saved. Nothing here is written."""
    account_id: str
    statement_date: str
    last_reconciled_on: object  # str or None
    beginning: Decimal  # statement beginning balance as entered
    ending: Decimal
    balance: object  # reconciliation_changes.BeginningBalance
    cleared_ids: tuple
    difference: Decimal
    balanced: bool
    last_reconciled_at: object = None  # saved reconciliation time (UTC), or None for older records

    def fingerprint(self):
        """Identifies exactly what was shown. A confirmation is valid only for an identical fingerprint."""
        return (self.account_id, self.statement_date, str(self.beginning), str(self.ending),
                str(self.balance.adjusted), tuple(c.sequence for c in self.balance.changes), self.cleared_ids)


def _cleared_before(history, book, account):
    """Lines already cleared, including one matched to an entry that was ticked against a paper statement."""
    ids = {cid for record in history.records(account) for cid in record.cleared_ids}
    return ids | {line.provider_id for line in book.lines if line.command_id and f"entry:{line.command_id}" in ids}


def reconciliation_preview(store, *, statement_date, beginning, ending, audit_entries=None):
    """Changes since the last reconciliation, the adjusted beginning balance and the tie-out. Refuses when the
    history is missing or unverifiable, or when the beginning does not continue the previous reconciliation."""
    book = _book(store)
    if book.bank_account_id is None:
        raise BankReviewError("No bank account is chosen for this feed. Nothing was saved.")
    try:
        date.fromisoformat(statement_date)
        begin, end = Decimal(beginning), Decimal(ending)
    except (ValueError, InvalidOperation):
        raise BankReviewError("Statement date must be YYYY-MM-DD and balances must be decimals.") from None
    account = book.bank_account_id
    history = load_state(store).get("reconciliation") or ReconciliationHistory()
    latest = history.latest(account)
    if latest is not None and begin != latest.ending_balance:
        raise BankReviewError(f"Statement beginning {begin} does not equal the previous reconciled ending "
                              f"{latest.ending_balance}. Nothing was saved.")
    previous_ending = latest.ending_balance if latest is not None else begin
    last_date = latest.statement_date if latest is not None else None
    entries = saved_audit_entries(store) if audit_entries is None else audit_entries
    if entries is None:
        raise BankReviewError("Change history is not available in this company file, so changes since the last "
                              "reconciliation cannot be shown. Nothing was saved.")
    try:
        # A statement is reconciled after its date, so a change made since then counts too: it has already
        # moved the reconciled balance in the books.
        changes = reconciliation_changes(entries, last_date, max(statement_date, _utc_today()),
                                         last_reconciled_at=latest.reconciled_at if latest is not None else None)
    except ChangeError as error:
        raise BankReviewError(f"Change history cannot be verified: {error}. Nothing was saved.") from None
    balance = beginning_balance(previous_ending, changes, account)
    cleared_before = _cleared_before(history, book, account)
    cleared = [line for line in book.lines
               if line.status in ("posted", "matched") and line.date <= statement_date
               and line.provider_id not in cleared_before]
    result = reconcile(balance.adjusted, end, [Item(line.provider_id, line.amount) for line in cleared])
    return ReconciliationPreview(account_id=account, statement_date=statement_date, last_reconciled_on=last_date,
                                 beginning=begin, ending=end, balance=balance,
                                 cleared_ids=tuple(line.provider_id for line in cleared),
                                 difference=result.difference, balanced=result.balanced,
                                 last_reconciled_at=latest.reconciled_at if latest is not None else None)


def _utc_today():
    return datetime.now(timezone.utc).date().isoformat()


@dataclass(frozen=True)
class ChangeWatch:
    """Changes to posted transactions since the last reconciliation, for the warning on the banking screen."""
    changes: tuple
    reconciled_changes: tuple  # the subset that touched reconciled splits
    problem: object  # str when history is missing or unverifiable, else None
    last_reconciled_on: object


def reconciliation_watch(store, *, as_of, audit_entries=None):
    """None when no feed or bank account exists. Otherwise the changes up to as_of, or the reason they are unknown."""
    book = read_book(store)
    if book is None or book.bank_account_id is None:
        return None
    latest = (load_state(store).get("reconciliation") or ReconciliationHistory()).latest(book.bank_account_id)
    last = latest.statement_date if latest is not None else None
    last_at = latest.reconciled_at if latest is not None else None
    entries = saved_audit_entries(store) if audit_entries is None else audit_entries
    if entries is None:
        return ChangeWatch((), (), "Change history is not available in this company file, so changes to posted "
                                   "transactions cannot be checked.", last)
    try:
        # Change times are in UTC, which can be a day ahead of the local date that as_of usually carries.
        changes = reconciliation_changes(entries, last, max(as_of, _utc_today()), last_reconciled_at=last_at)
    except ChangeError as error:
        return ChangeWatch((), (), f"Change history cannot be verified: {error}", last)
    return ChangeWatch(changes, tuple(c for c in changes if c.reconciled_touched), None, last)


def review_text(preview):
    """Plain lines describing exactly what the user is asked to confirm. Every amount is an exact decimal string."""
    balance = preview.balance
    lines = [f"Statement date {preview.statement_date}. Previous reconciled ending: {balance.previous_ending}."]
    if preview.last_reconciled_on is not None and preview.last_reconciled_at is None:
        lines.append("The last reconciliation was saved without a time. A change made later on that same day "
                     "is not listed here.")
    if balance.no_changes:
        lines.append("No changes since the last reconciliation.")
    else:
        if balance.adjustment != 0:
            lines.append("The beginning balance differs from the last reconciliation because of changes made by the "
                         "user, listed below.")
        else:
            lines.append("Changes were made by the user since the last reconciliation, listed below. They do not "
                         "change the beginning balance.")
        for change in balance.changes:
            scope = "reconciled split" if change.reconciled_touched else "not reconciled"
            bank = f"; bank lines {', '.join(change.bank_lines)}" if change.bank_lines else ""
            lines.append(f"  #{change.sequence} {change.action} {change.transaction_id} ({scope}); "
                         f"effect on bank {change.effect_on(preview.account_id)}{bank}; reason: {change.reason}; "
                         f"by {change.actor}")
    lines.append(f"Changes to reconciled splits: {balance.adjustment}.")
    lines.append(f"Adjusted beginning balance: {balance.adjusted}.")
    lines.append(f"Statement ending balance: {preview.ending}. Cleared items: {len(preview.cleared_ids)}. "
                 f"Difference: {preview.difference}.")
    if not preview.balanced:
        lines.append("The statement does not tie, so nothing can be saved.")
    return lines


def _confirmed_or_refuse(preview, confirmed):
    if confirmed is None:
        raise BankReviewError("Review the changes and confirm the adjusted beginning balance before saving. "
                              "Nothing was saved.")
    if confirmed.fingerprint() != preview.fingerprint():
        raise BankReviewError("The changes or balances changed since they were shown. Review them again. "
                              "Nothing was saved.")
    if not preview.balanced:
        raise BankReviewError(f"Difference {preview.difference}: the statement does not tie to the adjusted "
                              f"beginning balance {preview.balance.adjusted}. Nothing was saved.")


def _record_changes(preview):
    return tuple(change_record(c, preview.account_id) for c in preview.balance.changes)


def _candidate_ids(book, statement_date):
    """Posted or matched lines dated on or before the statement, whether or not already cleared."""
    return tuple(line.provider_id for line in book.lines
                 if line.status in ("posted", "matched") and line.date <= statement_date)


def earlier_reconciliation(store, statement_date, beginning, ending):
    """The saved reconciliation that this exact statement produced, or None.

    It matches when it is the latest record of the bank account, with the same statement date and ending balance,
    the same beginning (when the record stored one), and the cleared lines are exactly the lines this statement
    would clear. A retry of such a statement is answered with that earlier result, not refused for lack of
    cleared lines. Nothing is written."""
    book = read_book(store)
    if book is None or book.bank_account_id is None:
        return None
    try:
        begin, end = Decimal(beginning), Decimal(ending)
    except (TypeError, InvalidOperation):
        return None
    history = load_state(store).get("reconciliation") or ReconciliationHistory()
    latest = history.latest(book.bank_account_id)
    if latest is None or latest.statement_date != statement_date or latest.ending_balance != end:
        return None
    if latest.beginning is not None and latest.beginning != begin:
        return None
    if set(latest.cleared_ids) != set(_candidate_ids(book, statement_date)):
        return None
    return latest


def _generation(receipt, fallback):
    return fallback if receipt is None else receipt.generation


def _snapshot_generation(store):
    return CompanyStore(store.path).read().generation


def reconcile_native(store, service, *, statement_date, beginning, ending, actor, audit_entries=None,
                     confirmed=None):
    """Native reconciliation: the cleared lines' splits get GnuCash's reconcile flag and reconciled date.
    Cleared lines are posted or matched lines dated on or before the statement date and not cleared before.
    Refused (nothing written) unless the statement ties exactly. A retry of the same request is idempotent."""
    security.permit(store.path, "reconcile")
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
    earlier = earlier_reconciliation(store, statement_date, beginning, ending)
    if earlier is not None and earlier.cleared_ids:
        # Same statement, same cleared lines: the same native request, answered with its earlier receipt.
        cleared = [line for line in book.lines if line.provider_id in earlier.cleared_ids]
        start = begin if earlier.beginning is None else earlier.beginning
        native_start = start if earlier.adjusted_beginning is None else earlier.adjusted_beginning
        _, receipt, changed = _write_native_reconciliation(
            store, service, book, cleared, statement_date, start, earlier.ending_balance, actor,
            changed_ids=_changed_line_ids(earlier.changes), native_begin=native_start)
        return {"cleared": len(earlier.cleared_ids), "statement_date": statement_date, "difference": Decimal(0),
                "changed": list(changed), "generation": _generation(receipt, _snapshot_generation(store)),
                "replayed": True}
    state = load_state(store)
    history = state.get("reconciliation") or ReconciliationHistory()
    cleared_before = _cleared_before(history, book, book.bank_account_id)
    cleared = [line for line in book.lines
               if line.status in ("posted", "matched") and line.date <= statement_date
               and line.provider_id not in cleared_before]
    if not cleared:
        raise BankReviewError("No cleared lines are waiting for this statement. Nothing was saved.")
    preview = reconciliation_preview(store, statement_date=statement_date, beginning=beginning, ending=ending,
                                     audit_entries=audit_entries)
    _confirmed_or_refuse(preview, confirmed)
    snapshot, receipt, changed = _write_native_reconciliation(
        store, service, book, cleared, statement_date, begin, end, actor, preview=preview,
        changed_ids=_changed_line_ids(_record_changes(preview)), native_begin=preview.balance.adjusted)
    return {"cleared": len(cleared), "statement_date": statement_date, "difference": Decimal(0),
            "changed": list(changed), "generation": _generation(receipt, snapshot.generation)}


def _changed_line_ids(change_records):
    """Provider IDs of bank lines named by recorded changes (reconciliation records or confirmed previews)."""
    return {line_id for change in change_records for line_id in change.get("bank_lines", [])}


def _write_native_reconciliation(store, service, book, cleared, statement_date, begin, end, actor, preview=None,
                                 changed_ids=frozenset(), native_begin=None):
    """Mark the bank splits of the cleared lines natively and record the receipt. Returns (snapshot, receipt, changed).
    A cleared line whose posting was changed or removed by a recorded change (changed_ids) is not refused: it stays a
    cleared item, is listed as a change, and gets no native flag. The command ID is derived from the company, account,
    statement and split identities, so a repeated request returns the receipt of the first. The history record is
    written only for a new reconciliation (preview given). With no split left to flag, no native call is made."""
    # The native tie-out uses the adjusted beginning balance (it includes changes to reconciled splits). The history
    # record keeps the statement beginning as entered.
    native_begin = begin if native_begin is None else native_begin
    entries = {p["command_id"]: p for p in read_postings(store)}
    snapshot, native = service.inspect(store.path)
    transactions = {t["id"]: t for t in native.details["transactions"]}
    split_ids = []
    changed = []
    for line in cleared:
        entry = entries.get(line.command_id)
        linked = entry is not None and bool(entry.get("native_transaction_id"))
        transaction = transactions.get(entry["native_transaction_id"]) if linked else None
        bank = [s for s in (transaction or {}).get("splits", []) if s["account_id"] == book.bank_account_id]
        value = (Decimal(bank[0]["value"]["num"]) / Decimal(bank[0]["value"]["denom"])) if len(bank) == 1 else None
        if line.provider_id in changed_ids and value != line.amount:
            changed.append(line.provider_id)
            continue
        if not linked:
            raise BankReviewError(f"Line {line.provider_id} is not linked to a native transaction. "
                                  "Nothing was saved.")
        if len(bank) != 1:
            raise BankReviewError(f"Line {line.provider_id} has no single bank split natively. Nothing was saved.")
        if value != line.amount:
            raise BankReviewError(f"Line {line.provider_id} differs from its native split. Nothing was saved.")
        split_ids.append(bank[0]["id"])
    ids = tuple(line.provider_id for line in cleared)
    receipt = None
    if split_ids:
        command_id = str(uuid5(NAMESPACE_URL, "aera-native-recn:" + snapshot.metadata["company_id"] + ":"
                               + book.bank_account_id + ":" + statement_date + ":" + str(end) + ":" + str(native_begin)
                               + ":" + ",".join(sorted(split_ids))
                               # A statement redone after an undo is a new request, not a retry of the old one.
                               + (f":again{_undone(store, book.bank_account_id)}"
                                  if _undone(store, book.bank_account_id) else "")))
        try:
            receipt = service.reconcile_splits(store.path, command_id=command_id, account_id=book.bank_account_id,
                                               split_ids=split_ids, statement_date=statement_date,
                                               beginning=str(native_begin), ending=str(end),
                                               expected_generation=snapshot.generation, actor=actor, approved=True)
        except (ValueError, PermissionError) as error:
            raise BankReviewError(f"Native reconcile refused: {error}") from None
    if preview is not None:
        update_group(store, "reconciliation", ReconciliationHistory,
                     lambda h: (h, h.record(book.bank_account_id, statement_date, end, Decimal(0), ids,
                                            adjusted_beginning=preview.balance.adjusted,
                                            changes=_record_changes(preview),
                                            reconciled_at=_utc_now(), beginning=begin)))
    return snapshot, receipt, tuple(changed)


def _undone(store, account_id):
    return sum(1 for row in load_state(store).get("reconciliation_undone") or [] if row["account_id"] == account_id)


def undo_reconciliation(store, service, *, actor, account_id=None):
    """Undo the newest reconciliation of an account (the feed's bank account unless another is given): its cleared
    entries lose the reconcile mark and wait for a statement again. Pass service=None where no ledger marks were
    written (the demo company). Returns the statement date undone."""
    security.permit(store.path, "reconcile")
    book = _book(store) if account_id is None else read_book(store)
    account = account_id or book.bank_account_id
    history = load_state(store).get("reconciliation") or ReconciliationHistory()
    latest = history.latest(account) if account else None
    if latest is None:
        raise BankReviewError("There is no reconciliation to undo. Nothing was changed.")
    if service is not None:
        entries = {p["command_id"]: p for p in read_postings(store)}
        snapshot, native = service.inspect(store.path)
        transactions = {t["id"]: t for t in native.details["transactions"]}
        commands = {line.command_id for line in (book.lines if book else ()) if line.provider_id in latest.cleared_ids}
        commands |= {i[len("entry:"):] for i in latest.cleared_ids if i.startswith("entry:")}
        split_ids = []
        for command in sorted(c for c in commands if c):
            # An entry from an opened GnuCash file has no saved posting: its own transaction ID was recorded.
            identity = (entries.get(command) or {}).get("native_transaction_id") or command
            for split in transactions.get(identity, {}).get("splits", []):
                if (split["account_id"] == account and split["reconcile"] == "y"
                        and split["reconciled_at"].startswith(latest.statement_date)):
                    split_ids.append(split["id"])
        if split_ids:
            command_id = str(uuid5(NAMESPACE_URL, f"aera-undo-recn:{snapshot.metadata['company_id']}:"
                                   f"{account}:{latest.sequence}:{_undone(store, account)}"))
            try:
                service.unreconcile_splits(store.path, command_id=command_id, account_id=account,
                                           split_ids=split_ids, expected_generation=snapshot.generation,
                                           actor=actor, approved=True)
            except (ValueError, PermissionError) as error:
                raise BankReviewError(f"Undo refused: {error}. Nothing was changed.") from None
    row = {"account_id": account, "statement_date": latest.statement_date,
           "ending": str(latest.ending_balance), "actor": actor, "undone_at": _utc_now()}
    update_group(store, "reconciliation_undone", list, lambda rows: (list(rows) + [row], None))
    update_group(store, "reconciliation", ReconciliationHistory, lambda h: (h.without_latest(account), None))
    return latest.statement_date


def reconcile_account(store, statement_date, beginning, ending, *, audit_entries=None, confirmed=None):
    """Controlled-engine reconciliation. The caller passes the preview it showed the user as confirmed. Saved only
    when the confirmation matches the current preview and the statement ties to the adjusted beginning balance.
    The confirmed changes and adjusted beginning are stored in the reconciliation record. A retry of a statement
    already saved with the same cleared lines returns that saved record and writes nothing."""
    security.permit(store.path, "reconcile")
    earlier = earlier_reconciliation(store, statement_date, beginning, ending)
    if earlier is not None:
        return earlier
    preview = reconciliation_preview(store, statement_date=statement_date, beginning=beginning, ending=ending,
                                     audit_entries=audit_entries)
    _confirmed_or_refuse(preview, confirmed)
    return update_group(store, "reconciliation", ReconciliationHistory,
                        lambda h: (h, h.record(preview.account_id, statement_date, preview.ending,
                                               preview.difference, preview.cleared_ids,
                                               adjusted_beginning=preview.balance.adjusted,
                                               changes=_record_changes(preview),
                                               reconciled_at=_utc_now(), beginning=preview.beginning)))
