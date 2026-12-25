"""Payroll entries stored as the "payroll" group of the shared company records document.

Writes go through company_records.update_group, so every other record group (budgets,
reconciliation, receivables, ...) is loaded and written back unchanged.
"""
from aera import security
from aera.company_records import load_state, update_group


def append_entries(store, entries):
    security.permit(store.path, "payroll")
    entries = tuple(entries)
    return update_group(store, "payroll", tuple, lambda current: (current + entries, None))


def load_entries(store):
    return load_state(store).get("payroll", ())
