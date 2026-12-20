"""Pay runs stored as the "pay_runs" group of the shared company records document.

Active runs stay in "pay_runs" so payroll summaries and forms read only current runs. A run
that is reversed, replaced by a correction, or is itself a reversal is moved to the raw
"payroll_setup" group under "run_history" with all of its fields. The history keeps the full
audit trail without counting a reversed run or its reversal in reports.
"""
from aera.company_records import load_state, update_group
from aera.payroll_v1 import pay_run_from_dict, pay_run_to_dict

_HISTORY_GROUP = "payroll_setup"
_HISTORY_KEY = "run_history"
_ARCHIVED_STATUSES = ("reversed", "replaced")


def _decode_run(item):
    if hasattr(item, "results") and hasattr(item, "pay_date"):
        return item
    if isinstance(item, dict):
        return pay_run_from_dict(item)
    raise ValueError("a saved pay run has an unexpected shape")


def _history_group(current):
    if current is None:
        return {}
    if not isinstance(current, dict):
        raise ValueError("the payroll_setup record group has an unexpected shape")
    return dict(current)


def _history_runs(store):
    raw = load_state(store).get(_HISTORY_GROUP, {})
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise ValueError("the payroll_setup record group has an unexpected shape")
    history = raw.get(_HISTORY_KEY, ())
    if not isinstance(history, (list, tuple)):
        raise ValueError("saved payroll run history has an unexpected shape")
    return tuple(_decode_run(item) for item in history)


def save_pay_run(store, run):
    """Save one run. Active runs replace by run_id in pay_runs. Reversed originals, replaced
    originals and reversal runs are archived in payroll_setup.run_history, so summaries and
    forms never count them. The history write happens before the active copy is removed."""
    archived = run.status in _ARCHIVED_STATUSES or run.kind == "reversal"
    if archived:
        def mutate_history(current):
            group = _history_group(current)
            kept = [item for item in group.get(_HISTORY_KEY, ())
                    if (item.get("run_id") if isinstance(item, dict) else getattr(item, "run_id", None))
                    != run.run_id]
            kept.append(pay_run_to_dict(run))
            group[_HISTORY_KEY] = kept
            return group, None
        update_group(store, _HISTORY_GROUP, dict, mutate_history)

        def remove_active(current):
            return tuple(r for r in current if r.run_id != run.run_id), None
        update_group(store, "pay_runs", tuple, remove_active)
        return

    def mutate(current):
        kept = tuple(r for r in current if r.run_id != run.run_id)
        return kept + (run,), None
    update_group(store, "pay_runs", tuple, mutate)


def load_pay_runs(store):
    """Active saved runs only (drafts, approved, and not-yet-reversed corrections)."""
    raw = load_state(store).get("pay_runs", ())
    if not isinstance(raw, (list, tuple)):
        raise ValueError("saved pay runs have an unexpected shape")
    return tuple(_decode_run(item) for item in raw)


def load_all_pay_runs(store):
    """Active runs plus archived history, newest entry last within each list. A run id present
    in both lists is returned once, using the active copy."""
    active = load_pay_runs(store)
    seen = {run.run_id for run in active}
    history = tuple(run for run in _history_runs(store) if run.run_id not in seen)
    return active + history
