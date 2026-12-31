"""Service calls for the register and journal screens. Widgets call these; they do not post directly.

Posting goes through aera.postings.post_and_record, which uses CompanyService.post (approval, generation
check, validate_posting, receipts). Without a native engine nothing is posted and the reason is returned.
"""
from dataclasses import replace
from uuid import uuid4

from aera import list_status
from aera import bank_review
from aera.import_posting import reverse_batch
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record, read_postings
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.entries import EntryError, register_command, split_command

ACTOR = "aera-desktop-ui"


class PostingRefused(EntryError):
    """Nothing was posted. The message says why."""


def _company(workspace):
    if workspace is None:
        raise PostingRefused("No company is open. Nothing was posted.")
    metadata = CompanyStore(workspace.path).read().metadata
    return metadata["company_id"], metadata.get("currency", "USD")


def post_command(workspace, command):
    """Post one command through the posting service. Returns the receipt."""
    if workspace is None:
        raise PostingRefused("No company is open. Nothing was posted.")
    if workspace.service is None:
        raise PostingRefused("Posting needs the native GnuCash engine, which is not configured "
                             "(AERA_GNUCASH_PYTHON). Nothing was posted.")
    try:
        receipt = post_and_record(workspace.service, workspace.path, command, actor=ACTOR)
    except (ValueError, PermissionError) as error:
        raise PostingRefused(f"Posting refused: {error}. Nothing was posted.") from error
    if command.description.startswith("Reversal of "):
        bank_review.release_dead_entries(CompanyStore(workspace.path))
    return receipt


def company_currency(workspace):
    """(company_id, currency) for building commands."""
    return _company(workspace)


def generation(workspace):
    """Company revision before a post, used by recovery.after_post."""
    return CompanyStore(workspace.path).read().generation


def accounts(workspace, *, every=False):
    """(id, name, type) for accounts that can be chosen for a new entry: active accounts that are not groups.
    every=True adds the others, for names and for viewing history."""
    data = services.read_accounts(workspace)
    if not every and workspace is not None:
        hidden = set(list_status.inactive(CompanyStore(workspace.path), "accounts"))
        hidden |= {a["account_id"] for a in (data.get("chart") or {}).get("accounts", ()) if a["placeholder"]}
        data = dict(data, types={k: v for k, v in data["types"].items() if k not in hidden})
    return [(acct_id, data["names"].get(acct_id, acct_id), acct_type)
            for acct_id, acct_type in sorted(data["types"].items(), key=lambda kv: data["names"].get(kv[0], kv[0]))]


def account_names(workspace):
    return {acct_id: name for acct_id, name, _type in accounts(workspace, every=True)}


def saved_postings(workspace):
    if workspace is None:
        return []
    return read_postings(CompanyStore(workspace.path))


def refuse_inactive(workspace, identities):
    closed = list_status.inactive(CompanyStore(workspace.path), "accounts")
    for identity in identities:
        if identity in closed:
            name = account_names(workspace).get(identity, "That account")
            raise PostingRefused(f"{name} is inactive. Choose another account or make it active. Nothing was posted.")


def new_register_command(workspace, account_id, transfer_id, posted_on, description, deposit, withdrawal):
    company_id, currency = _company(workspace)
    refuse_inactive(workspace, (account_id, transfer_id))
    return register_command(company_id, currency, account_id, transfer_id, posted_on, description,
                            deposit=deposit, withdrawal=withdrawal)


def new_split_command(workspace, posted_on, description, lines):
    company_id, currency = _company(workspace)
    command = split_command(company_id, currency, posted_on, description, lines)
    refuse_inactive(workspace, [split.account_id for split in command.splits])
    return command


def reversal_for(workspace, command_id, reversal_date, reason):
    """Reversing command for a saved posting (void by reversal; the original is never deleted).
    Refused when that reversal is already recorded."""
    if not reason or not reason.strip():
        raise PostingRefused("A reason is required to void an entry.")
    saved = next((p for p in saved_postings(workspace) if p["command_id"] == command_id), None)
    if saved is None:
        raise PostingRefused("That entry is not in the saved postings.")
    types = services.read_accounts(workspace)["types"]
    if any(types.get(account) in ("RECEIVABLE", "PAYABLE") for account, _value in saved["splits"]):
        raise PostingRefused("This entry belongs to an invoice or bill, so it cannot be voided by itself. Use a "
                             "credit note or a refund under Customers and vendors. Nothing was changed.")
    company_id, currency = _company(workspace)
    original = PostingCommand(saved["command_id"], company_id, saved["posted_on"], currency,
                              saved["description"],
                              tuple(SplitInput(account, value) for account, value in saved["splits"]))
    (reversal,) = reverse_batch([original], reversal_date, reason)
    # Name the entry being reversed rather than its internal number.
    reversal = replace(reversal, description=f"Reversal of {saved['description'] or saved['posted_on']}: "
                                             f"{reason.strip()}"[:500])
    if any(p["command_id"] == reversal.command_id for p in saved_postings(workspace)):
        raise PostingRefused("This entry has already been voided by a reversal.")
    return reversal


CHANGE_ACTOR = "aera-desktop-ui"


def check_change_allowed(workspace):
    """Refuses before any reason is asked for: no company, a demo company, or no native engine."""
    if workspace is None:
        raise PostingRefused("No company is open. Nothing was changed.")
    if workspace.demo:
        raise PostingRefused("[DEMO] Demo companies do not change posted transactions. Nothing was changed.")
    if workspace.service is None:
        raise PostingRefused("Changing a posting needs the native GnuCash engine, which is not configured "
                             "(AERA_GNUCASH_PYTHON). Nothing was changed.")


def _saved_native_id(workspace, command_id):
    saved = next((p for p in saved_postings(workspace) if p["command_id"] == command_id), None)
    if saved is None:
        raise PostingRefused("That entry is not in the saved postings. Nothing was changed.")
    if not saved.get("native_transaction_id"):
        raise PostingRefused("That entry is not linked to a native transaction. Nothing was changed.")
    return saved, saved["native_transaction_id"]


def bank_lines_for_posting(workspace, command_id):
    """Saved bank lines that point to this posting, for the warning before a change is confirmed."""
    _saved, native_id = _saved_native_id(workspace, command_id)
    return workspace.service.bank_lines_for_transaction(workspace.path, native_id)


def edit_posting(workspace, command_id, *, description, posted_on, reason):
    """Edit the description and date of a saved posting through CompanyService.edit_transaction. The splits are
    kept. Refusals (reconciled, linked document, closed period, bad text) come back as PostingRefused with the
    service's message; nothing is written."""
    check_change_allowed(workspace)
    saved, native_id = _saved_native_id(workspace, command_id)
    splits = tuple(SplitInput(account, value) for account, value in saved["splits"])
    try:
        return workspace.service.edit_transaction(
            workspace.path, command_id=str(uuid4()), transaction_id=native_id, description=description,
            posted_on=posted_on, splits=splits, reason=reason,
            expected_generation=CompanyStore(workspace.path).read().generation, actor=CHANGE_ACTOR, approved=True)
    except (ValueError, PermissionError) as error:
        raise PostingRefused(f"Change refused: {error}") from None


def delete_posting(workspace, command_id, *, reason):
    """Delete a saved posting through CompanyService.delete_transaction. Refusals come back as PostingRefused."""
    check_change_allowed(workspace)
    _saved, native_id = _saved_native_id(workspace, command_id)
    try:
        receipt = workspace.service.delete_transaction(
            workspace.path, command_id=str(uuid4()), transaction_id=native_id, reason=reason,
            expected_generation=CompanyStore(workspace.path).read().generation, actor=CHANGE_ACTOR, approved=True)
    except (ValueError, PermissionError) as error:
        raise PostingRefused(f"Change refused: {error}") from None
    bank_review.release_dead_entries(CompanyStore(workspace.path), deleted=(command_id,))
    return receipt
