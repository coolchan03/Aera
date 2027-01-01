"""Company workflow glue: every record group is loaded from and saved to the .aera file.

Each update loads the full records document, changes one group, and saves the document back
through CompanyStore.save_records. Callers reopen the store as needed; nothing is held in memory
between calls.
"""
from aera import list_history
from aera.ar_ap import ReceivablesBook
from aera.records_store import decode_records, encode_records


def load_state(store):
    text = store.load_records()
    return {} if text is None else decode_records(text)


def update_group(store, group, factory, mutate):
    """Load the document, let mutate change one group, save, and return mutate's second value.

    mutate receives the current group (or factory() when absent) and returns (new_group, result).
    """
    state = load_state(store)
    current = state[group] if group in state else factory()
    tracked = list_history.TRACKED.get(group)
    before = list_history.copy_of(current) if tracked else None
    new_group, result = mutate(current)
    state[group] = new_group
    if tracked:
        found = list_history.changes(before, new_group)
        if found:
            state[list_history.GROUP] = list_history.extended(state.get(list_history.GROUP), store.path, tracked, found)
    store.save_records(encode_records(state))
    return result


def aging_summaries(store, as_of, buckets=(30, 60, 90)):
    """AR and AP aging summaries computed from the saved receivables book."""
    book = load_state(store).get("receivables") or ReceivablesBook()
    return book.summary("AR", as_of, buckets), book.summary("AP", as_of, buckets)
