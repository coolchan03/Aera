"""Persist payroll entries in the company file through CompanyStore's records codec.

The records codec holds one versioned body per company file. This module stores the payroll
entries as one JSON array in that body. Whatever else uses the records body must share it;
see the report for the coordination note.
"""
import json

from aera.payroll_flow import PayrollEntry


def save_entries(store, entries):
    text = json.dumps([e.to_dict() for e in entries], sort_keys=True, separators=(",", ":"))
    store.save_records(text)


def load_entries(store):
    text = store.load_records()
    if text is None:
        return ()
    return tuple(PayrollEntry.from_dict(item) for item in json.loads(text))
