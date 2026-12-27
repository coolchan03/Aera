"""Post an approved pay run's journal through the common native posting boundary.

The journal lines come from payroll_v1.journal_for_run (exact, balanced). They are converted into
an ordinary PostingCommand and sent through CompanyService.post, which validates it with
validate_posting and publishes only after native read-back. If the native runtime is unavailable,
nothing is posted and the run keeps journal_status "pending native". Any other failure (validation,
native read-back) is raised and the run is not changed.
"""
from dataclasses import replace
from datetime import date
from decimal import Decimal
import uuid

from aera import security
from aera.engine import NativeRuntimeUnavailable
from aera.models import PostingCommand, SplitInput
from aera.payroll_accounts import refuse_demo_mapping
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.payroll_v1 import PayrollV1Error, approve_run, journal_for_run
from aera.postings import read_postings, record_posting
from aera.storage import CompanyStore

PENDING = "pending native"
POSTED = "posted native"
_NAMESPACE = uuid.UUID("6f1c5a2e-4b7d-4e8a-9c3f-2d0b8a7e1f10")


def pay_run_command(run, accounts, company_id, currency="USD"):
    """Deterministic command for an approved run: the same run always yields the same command ID,
    so a retried post returns the existing receipt instead of posting twice."""
    journal = journal_for_run(run, accounts)
    if not journal.balanced:
        raise PayrollV1Error("payroll journal does not balance; nothing posted")
    if journal.posting_status != PENDING:
        raise PayrollV1Error("unexpected payroll journal status")
    splits = tuple(SplitInput(account, format(Decimal(amount), "f")) for account, amount in journal.lines)
    command_id = str(uuid.uuid5(_NAMESPACE, f"{company_id}:{run.run_id}"))
    return PostingCommand(command_id, company_id, run.pay_date.isoformat(), currency,
                          f"Payroll run {run.run_id}", splits)


def post_pay_run(service, path, run, accounts, *, company_id, expected_generation, actor, approved=False):
    """Return the run with its journal status updated. Raises if native posting fails for a reason
    other than the runtime being unavailable."""
    security.permit(path, "payroll")
    security.permit(path, "post")
    if run.status != "approved":
        raise PayrollV1Error(f"only an approved run can be posted; this run is {run.status}")
    command = pay_run_command(run, accounts, company_id)
    if service is None:
        return replace(run, journal_status=PENDING, native_transaction_id="")
    try:
        receipt = service.post(path, command, expected_generation=expected_generation, actor=actor,
                               approved=approved)
    except NativeRuntimeUnavailable:
        return replace(run, journal_status=PENDING, native_transaction_id="")
    if not receipt.native_transaction_id:
        raise PayrollV1Error("native post returned no transaction id; the run is not marked posted")
    return replace(run, journal_status=POSTED, native_transaction_id=receipt.native_transaction_id)


def saved_run(store, run_id):
    for run in load_pay_runs(store):
        if run.run_id == run_id:
            return run
    raise PayrollV1Error(f"no saved pay run {run_id!r}")


def post_saved_pay_run(service, path, run_id, accounts, *, expected_generation, actor, approved=False):
    """Post a saved approved run and save its journal status. A run already marked posted with a
    transaction id is returned unchanged without a native call. A retry of a run whose earlier post
    was recorded natively returns that receipt (CompanyService.post is keyed by the run's command ID),
    so one run never yields two transactions. Refusals raise before anything is saved."""
    store = CompanyStore(path)
    security.permit(store.path, "payroll")
    security.permit(store.path, "post")
    refuse_demo_mapping(store)
    run = saved_run(store, run_id)
    if run.journal_status == POSTED and run.native_transaction_id:
        return run
    company_id = store.read().metadata["company_id"]
    updated = post_pay_run(service, path, run, accounts, company_id=company_id,
                           expected_generation=expected_generation, actor=actor, approved=approved)
    if updated != run:
        if updated.journal_status == POSTED:
            # keep the app's own record, which reports and balances read
            record_posting(store, pay_run_command(run, accounts, company_id), updated.native_transaction_id)
        save_pay_run(store, updated)
    return updated


def void_saved_pay_run(service, path, run_id, *, reason, void_on, actor):
    """Void a saved pay run, reversing its ledger entry if posted. Later approved runs that pay the same
    people must be voided first: their wage bases were figured with this run's wages included."""
    store = CompanyStore(path)
    security.permit(store.path, "payroll")
    run = saved_run(store, run_id)
    if run.status == "void":
        raise PayrollV1Error(f"pay run {run_id} is already void")
    reason = str(reason or "").strip()
    if not reason or len(reason) > 500:
        raise PayrollV1Error("give a reason of up to 500 characters")
    try:
        on = date.fromisoformat(str(void_on).strip())
    except ValueError:
        raise PayrollV1Error("the void date must be YYYY-MM-DD") from None
    if on < run.pay_date:
        raise PayrollV1Error("the void date cannot be before the pay date")
    people = {r.employee_id for r in run.results}
    later = [other.run_id for other in load_pay_runs(store)
             if other.status == "approved" and other.year == run.year and other.pay_date > run.pay_date
             and people & {r.employee_id for r in other.results}]
    if run.status == "approved" and later:
        raise PayrollV1Error(f"void the later pay run(s) first: {', '.join(sorted(later))}")
    if run.journal_status == POSTED:
        security.permit(store.path, "post")
        if service is None:
            raise PayrollV1Error("the run is posted and no native engine is configured to reverse it")
        snapshot = store.read()
        company_id = snapshot.metadata["company_id"]
        original_id = str(uuid.uuid5(_NAMESPACE, f"{company_id}:{run.run_id}"))
        original = next((p for p in read_postings(store) if p["command_id"] == original_id), None)
        if original is None:
            raise PayrollV1Error("the saved ledger entry for this run is missing, so it cannot be reversed")
        command = PostingCommand(str(uuid.uuid5(_NAMESPACE, f"{company_id}:{run.run_id}:void")), company_id,
                                 on.isoformat(), "USD", f"Void payroll run {run.run_id}: {reason}",
                                 tuple(SplitInput(a, format(-Decimal(v), "f")) for a, v in original["splits"]))
        try:
            receipt = service.post(path, command, expected_generation=snapshot.generation, actor=actor,
                                   approved=True)
        except NativeRuntimeUnavailable:
            raise PayrollV1Error("the native runtime is unavailable; nothing was voided") from None
        if not receipt.native_transaction_id:
            raise PayrollV1Error("native post returned no transaction id; the run is not marked void")
        record_posting(store, command, receipt.native_transaction_id)
    voided = replace(run, status="void")
    save_pay_run(store, voided)
    return voided


def approve_saved_pay_run(store, run_id, approver):
    security.permit(store.path, "payroll")
    run = saved_run(store, run_id)
    approved = approve_run(run, approver)
    save_pay_run(store, approved)
    return approved

