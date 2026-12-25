"""Correct a legacy net-basis deposit by reverse and re-record. The saved deposit is never rewritten.

For one deposit flagged "needs review" (applied to invoices by the net amount, before the gross rule):
  1. Its saved applications are reversed with refunds on the same invoices (REV-<old id>); the old
     deposit row and its payments stay exactly as saved. If the deposit has a native journal, the
     reversal is a counter-journal posted under the correction command ID.
  2. The same gross amount is re-recorded as a NEW deposit (its id links back through replaces_deposit_id)
     and posted through the existing deposit path.
  3. A record in the "deposit_corrections" group carries the reason, the old and new ids and the native
     transaction ids. It is written in the same save as the receivables book.
A correction that would leave an invoice with a negative balance is refused and nothing is saved.
Retrying the same command ID returns the saved record and adds nothing.
"""
import uuid
from decimal import Decimal, InvalidOperation

from aera import arap_posting as ap
from aera import security
from aera.ar_ap import ReceivablesBook
from aera.company import _decimal_text
from aera.company_records import load_state
from aera.models import PostingCommand, SplitInput
from aera.records_store import encode_records
from aera.postings import record_posting
from aera.storage import CompanyStore

REASON = "Correct net-basis deposit to gross basis"
GROUP = "deposit_corrections"
_NAMESPACE = uuid.UUID("7c1d5e2a-4b8f-4e3a-9a61-2f0d6b8c5e17")


class CorrectionRefused(ValueError):
    """A refusal with a message the UI shows verbatim. Nothing was changed."""


def _command_uuid(command_id):
    try:
        if uuid.UUID(command_id).int == 0:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise CorrectionRefused("A command ID (UUID) is required. Nothing was changed.") from None
    return command_id


def new_deposit_id(command_id):
    """Stable for one command, so a retry names the same replacement deposit."""
    return "DEP-" + uuid.uuid5(_NAMESPACE, command_id).hex[:8]


def plan_correction(book, deposit_id, new_id="DEP-preview"):
    """Work out the reversal and the gross re-record on a copy of the book. Pure; raises CorrectionRefused."""
    data = book.to_dict()
    fee_row = next((f for f in data["fees"] if f["deposit_id"] == deposit_id), None)
    if fee_row is None:
        raise CorrectionRefused(f"No deposit {deposit_id!r} in this company. Nothing was changed.")
    if deposit_id not in book.legacy_net_deposits():
        raise CorrectionRefused(
            f"Deposit {deposit_id} is not a net-basis deposit that needs review. Nothing was changed.")
    work = ReceivablesBook.from_dict(data)
    touched = [(doc["id"], Decimal(amount)) for doc in data["documents"]
               for payment_id, amount, _on in doc["payments"] if payment_id == deposit_id]
    refund_id = f"REV-{deposit_id}"
    for doc_id, amount in touched:
        try:
            work.refund(doc_id, deposit_id, refund_id, amount)
        except ValueError as error:
            raise CorrectionRefused(f"Reversing {deposit_id} on {doc_id} failed: {error}. "
                                    "Nothing was changed.") from None
        if work.balance(doc_id) < 0:
            raise CorrectionRefused(
                f"Reversing {deposit_id} would leave {doc_id} with a negative balance, so the gross "
                "deposit cannot be re-applied without going negative. Nothing was changed.")
    try:
        result = work.deposit(fee_row["party"], Decimal(fee_row["gross"]), Decimal(fee_row["fee"]),
                              new_id, on=fee_row["on"])
    except ValueError as error:
        raise CorrectionRefused(f"Gross deposit could not be re-recorded: {error}. Nothing was changed.") from None
    for doc_id, _amount in touched:
        if work.balance(doc_id) < 0:
            raise CorrectionRefused(
                f"Re-applying {new_id} on the gross basis would take {doc_id} below zero. Nothing was changed.")
    plan = {
        "deposit_id": deposit_id,
        "gross": fee_row["gross"], "fee": fee_row["fee"], "on": fee_row["on"],
        "reversed": [[doc_id, str(amount)] for doc_id, amount in touched],
        "applied": [[doc_id, str(amount)] for doc_id, amount in result["allocations"]],
        "applied_total": str(sum((amount for _doc, amount in result["allocations"]), Decimal("0"))),
        "unapplied": str(result["unapplied"]),
        "new_deposit_id": new_id,
    }
    return work, plan


def preview(store, deposit_id):
    """What a correction would do, for the confirmation dialog. Refusals raise CorrectionRefused."""
    book = load_state(store).get("receivables") or ReceivablesBook()
    _work, plan = plan_correction(book, deposit_id)
    return plan


def _native_reversal(service, path, deposit_id, link, command_id, actor):
    snapshot, native = service.inspect(path)
    txn = next((t for t in native.details["transactions"] if t["id"] == link.native_transaction_id), None)
    if txn is None:
        raise CorrectionRefused(f"The native posting for {deposit_id} is missing. Nothing was changed.")
    splits = []
    for split in txn["splits"]:
        negated = -Decimal(_decimal_text(split["value"]))
        splits.append(SplitInput(split["account_id"], f"{negated:.2f}"))
    command = PostingCommand(command_id, snapshot.metadata["company_id"], txn["posted_on"], "USD",
                             f"{REASON}: {deposit_id}", tuple(splits), kind="document")
    receipt = service.post(path, command, expected_generation=snapshot.generation, actor=actor, approved=True)
    record_posting(CompanyStore(path), command, receipt.native_transaction_id)
    return receipt.native_transaction_id


def correct_legacy_deposit(path, deposit_id, command_id, reason, approved, *, service=None,
                           actor="aera-ui"):
    """Reverse one legacy net-basis deposit and re-record it on the gross basis. Returns the saved record.

    service is needed only when the deposit has a native journal (reversed) or when the gross deposit is to
    be posted natively. Without a service the correction is saved and the new deposit stays pending.
    """
    if approved is not True:
        raise PermissionError("Correction requires explicit approval.")
    security.permit(path, "post")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise CorrectionRefused("A reason of 1 to 500 characters is required. Nothing was changed.")
    command_id = _command_uuid(command_id)
    if not isinstance(actor, str) or not actor.strip():
        raise CorrectionRefused("An actor is required. Nothing was changed.")
    store = CompanyStore(path)
    state = load_state(store)
    rows = list(state.get(GROUP) or [])
    same = next((r for r in rows if r["command_id"] == command_id), None)
    if same is not None:
        if same["replaces_deposit_id"] != deposit_id:
            raise CorrectionRefused("This command ID was used for another correction. Nothing was changed.")
        return _ensure_new_posted(service, path, same, actor)
    prior = next((r for r in rows if r["replaces_deposit_id"] == deposit_id), None)
    if prior is not None:
        raise CorrectionRefused(
            f"Deposit {deposit_id} is already reversed and replaced by {prior['replaced_by_deposit_id']}. "
            "Nothing was changed.")
    book = state.get("receivables") or ReceivablesBook()
    new_id = new_deposit_id(command_id)
    work, plan = plan_correction(book, deposit_id, new_id)
    native_reversal = ""
    original = ""
    link = ap.links_from_state(state).get("deposit:" + deposit_id)
    if link is not None and link.native_transaction_id:
        if service is None:
            raise CorrectionRefused(
                f"Deposit {deposit_id} has a ledger posting, and the GnuCash engine is not configured, so "
                "it cannot be reversed. Nothing was changed.")
        original = link.native_transaction_id
        native_reversal = _native_reversal(service, path, deposit_id, link, command_id, actor.strip())
    row = {
        "command_id": command_id,
        "reason": REASON,
        "note": reason.strip(),
        "replaces_deposit_id": deposit_id,
        "replaced_by_deposit_id": new_id,
        "refunds": plan["reversed"],
        "original_native_transaction_id": original,
        "native_reversal_transaction_id": native_reversal,
        "actor": actor.strip(),
    }
    state[GROUP] = rows + [row]
    state["receivables"] = work
    store.save_records(encode_records(state))
    return _ensure_new_posted(service, path, row, actor.strip())


def _ensure_new_posted(service, path, row, actor):
    """Post the gross deposit natively when a service is given. Idempotent: a saved link is returned."""
    result = dict(row)
    if service is None:
        result["new_deposit_ledger"] = ap.PENDING
        return result
    try:
        link = ap.post_deposit(service, path, row["replaced_by_deposit_id"], actor=actor)
        result["new_deposit_ledger"] = ap.ledger_label(link)
    except ap.ArapPostingError as error:
        result["new_deposit_ledger"] = f"{ap.PENDING}: {error}"
    return result
