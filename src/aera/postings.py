"""Saved posting history. Every accepted posting is recorded in the company file's postings group,
so reports and the UI can read it back after a restart. Posting itself goes through CompanyService.post."""
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore


def _entry(command):
    return {"command_id": command.command_id, "posted_on": command.posted_on,
            "description": command.description,
            "splits": [[s.account_id, s.value] for s in command.splits]}


def read_postings(store):
    """All recorded postings, oldest first, as plain dicts."""
    return list(load_state(store).get("postings", []))


def record_posting(store, command):
    """Record a posting once; returns True when this call added it."""
    entry = _entry(command)

    def append(postings):
        if any(p["command_id"] == command.command_id for p in postings):
            return postings, False
        return postings + [entry], True

    return update_group(store, "postings", list, append)


def post_and_record(service, path, command, *, actor):
    """Post through the engine boundary, then record the posting in the saved file."""
    store = CompanyStore(path)
    receipt = service.post(path, command, expected_generation=store.read().generation,
                           actor=actor, approved=True)
    record_posting(CompanyStore(path), command)
    return receipt
