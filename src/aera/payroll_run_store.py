"""Pay runs stored as the "pay_runs" group of the shared company records document.

A run is saved as a whole: saving a run with an existing run_id replaces that run, so a draft
can be followed by its approved state. Other record groups are preserved by update_group.
"""
from aera import security
from aera.company_records import load_state, update_group


def save_pay_run(store, run):
    security.permit(store.path, "payroll")

    def mutate(current):
        kept = tuple(r for r in current if r.run_id != run.run_id)
        return kept + (run,), None
    return update_group(store, "pay_runs", tuple, mutate)


def load_pay_runs(store):
    return load_state(store).get("pay_runs", ())
