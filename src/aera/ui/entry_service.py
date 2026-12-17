"""Service calls for the register and journal screens. Widgets call these; they do not post directly.

Posting goes through aera.postings.post_and_record, which uses CompanyService.post (approval, generation
check, validate_posting, receipts). Without a native engine nothing is posted and the reason is returned.
"""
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
        return post_and_record(workspace.service, workspace.path, command, actor=ACTOR)
    except (ValueError, PermissionError) as error:
        raise PostingRefused(f"Posting refused: {error}. Nothing was posted.") from error


def company_currency(workspace):
    """(company_id, currency) for building commands."""
    return _company(workspace)


def generation(workspace):
    """Company revision before a post, used by recovery.after_post."""
    return CompanyStore(workspace.path).read().generation


def accounts(workspace):
    """(id, name, type) for accounts that can be chosen. Empty for a real company: the UI has no account list
    for it yet, and the screens say so rather than guessing."""
    data = services.read_accounts(workspace)
    return [(acct_id, data["names"].get(acct_id, acct_id), acct_type)
            for acct_id, acct_type in sorted(data["types"].items(), key=lambda kv: data["names"].get(kv[0], kv[0]))]


def account_names(workspace):
    return {acct_id: name for acct_id, name, _type in accounts(workspace)}


def saved_postings(workspace):
    if workspace is None:
        return []
    return read_postings(CompanyStore(workspace.path))


def new_register_command(workspace, account_id, transfer_id, posted_on, description, deposit, withdrawal):
    company_id, currency = _company(workspace)
    return register_command(company_id, currency, account_id, transfer_id, posted_on, description,
                            deposit=deposit, withdrawal=withdrawal)


def new_split_command(workspace, posted_on, description, lines):
    company_id, currency = _company(workspace)
    return split_command(company_id, currency, posted_on, description, lines)


def reversal_for(workspace, command_id, reversal_date, reason):
    """Reversing command for a saved posting (void by reversal; the original is never deleted).
    Refused when that reversal is already recorded."""
    if not reason or not reason.strip():
        raise PostingRefused("A reason is required to void an entry.")
    saved = next((p for p in saved_postings(workspace) if p["command_id"] == command_id), None)
    if saved is None:
        raise PostingRefused("That entry is not in the saved postings.")
    company_id, currency = _company(workspace)
    original = PostingCommand(saved["command_id"], company_id, saved["posted_on"], currency,
                              saved["description"],
                              tuple(SplitInput(account, value) for account, value in saved["splits"]))
    (reversal,) = reverse_batch([original], reversal_date, reason)
    if any(p["command_id"] == reversal.command_id for p in saved_postings(workspace)):
        raise PostingRefused("This entry has already been voided by a reversal.")
    return reversal
