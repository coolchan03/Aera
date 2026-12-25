"""Saved posting history. Every accepted posting is recorded in the company file's postings group,
so reports and the UI can read it back after a restart. Posting itself goes through CompanyService.post."""
from aera import security
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore


def _entry(command, native_transaction_id=None):
    entry = {"command_id": command.command_id, "posted_on": command.posted_on,
             "description": command.description,
             "splits": [[s.account_id, s.value] for s in command.splits]}
    if native_transaction_id:
        # Links the saved entry to its native transaction so native reconciliation can find the splits.
        entry["native_transaction_id"] = native_transaction_id
    return entry


def read_postings(store):
    """All recorded postings, oldest first, as plain dicts."""
    return list(load_state(store).get("postings", []))


def record_posting(store, command, native_transaction_id=None):
    """Record a posting once; returns True when this call added it."""
    security.permit(store.path, "post")
    entry = _entry(command, native_transaction_id)

    def append(postings):
        if any(p["command_id"] == command.command_id for p in postings):
            return postings, False
        return postings + [entry], True

    return update_group(store, "postings", list, append)


def post_and_record(service, path, command, *, actor):
    """Post through the engine boundary, then record the posting in the saved file."""
    security.permit(path, "post")
    store = CompanyStore(path)
    receipt = service.post(path, command, expected_generation=store.read().generation,
                           actor=actor, approved=True)
    record_posting(CompanyStore(path), command, native_transaction_id=receipt.native_transaction_id)
    return receipt
