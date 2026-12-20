"""Post an approved pay run's journal through the common native posting boundary.

The journal lines come from payroll_v1.journal_for_run (exact, balanced). They are converted into
an ordinary PostingCommand and sent through CompanyService.post, which validates it with
validate_posting and publishes only after native read-back. If the native runtime is unavailable,
nothing is posted and the run keeps journal_status "pending native". Any other failure (validation,
native read-back) is raised and the run is not changed.
"""
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
import uuid

from aera.account_changes import account_identity
from aera.engine import NativeRuntimeUnavailable
from aera.models import PostingCommand, SplitInput
from aera.payroll_accounts import refuse_demo_mapping
from aera.payroll_run_store import load_all_pay_runs, save_pay_run
from aera.payroll_v1 import (EmployeeResult, PayrollV1Error, approve_run, correction_run,
                             journal_for_run, reversal_run, run_payroll)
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
    for run in load_all_pay_runs(store):
        if run.run_id == run_id:
            return run
    raise PayrollV1Error(f"no saved pay run {run_id!r}")


def post_saved_pay_run(service, path, run_id, accounts, *, expected_generation, actor, approved=False):
    """Post a saved approved run and save its journal status. A run already marked posted with a
    transaction id is returned unchanged without a native call. A retry of a run whose earlier post
    was recorded natively returns that receipt (CompanyService.post is keyed by the run's command ID),
    so one run never yields two transactions. Refusals raise before anything is saved."""
    store = CompanyStore(path)
    refuse_demo_mapping(store)
    run = saved_run(store, run_id)
    if run.status in ("reversed", "replaced"):
        raise PayrollV1Error(f"this run is {run.status} and cannot be posted")
    if run.journal_status == POSTED and run.native_transaction_id:
        return run
    company_id = store.read().metadata["company_id"]
    updated = post_pay_run(service, path, run, accounts, company_id=company_id,
                           expected_generation=expected_generation, actor=actor, approved=approved)
    if updated != run:
        save_pay_run(store, updated)
    return updated


def reverse_saved_pay_run(service, path, run_id, accounts, *, actor, reason,
                          expected_generation, approved=False, reversal_date=None):
    """Post the exact reversal of a saved, posted pay run and keep both runs in history.

    The original must already be posted natively. The reversal needs a named actor who is
    neither the original preparer nor the original approver, and a reason. The reversal run
    has a deterministic id and command id, so a retry after the first success posts nothing
    new. If the native post fails, no run record is changed.
    """
    store = CompanyStore(path)
    refuse_demo_mapping(store)
    original = saved_run(store, run_id)
    if original.journal_status != POSTED or not original.native_transaction_id:
        raise PayrollV1Error("only a posted pay run can be reversed; nothing was changed")
    reversal = reversal_run(original, actor, reason, reversal_date=reversal_date)
    existing = [r for r in load_all_pay_runs(store) if r.run_id == reversal.run_id]
    if existing:
        raise PayrollV1Error(f"a reversal with id {reversal.run_id!r} already exists")
    company_id = store.read().metadata["company_id"]
    posted = post_pay_run(service, path, reversal, accounts, company_id=company_id,
                          expected_generation=expected_generation, actor=actor, approved=approved)
    if posted.journal_status != POSTED or not posted.native_transaction_id:
        raise PayrollV1Error("the reversal could not be posted; the original run was not changed")
    original_done = replace(original, status="reversed", reversed_by=reversal.run_id)
    save_pay_run(store, original_done)
    save_pay_run(store, posted)
    return original_done, posted


def correct_saved_pay_run(service, path, run_id, accounts, *, actor, reason,
                          expected_generation, approved=False, replacement_employees=None,
                          replacement_rules=None, replacement_results=None, preparer=None,
                          reversal_date=None):
    """Post a reversal and save a linked replacement draft for a posted pay run.

    Supply either replacement_results (a sequence of EmployeeResult) or replacement_employees
    with replacement_rules (then run_payroll computes the replacement with the sourced rules).
    The replacement is saved as a draft under <run_id>-C and must be approved by someone other
    than its preparer and then posted separately. A retry cannot add a second correction because
    the original becomes 'replaced' and the replacement id already exists.
    """
    store = CompanyStore(path)
    refuse_demo_mapping(store)
    original = saved_run(store, run_id)
    if original.journal_status != POSTED or not original.native_transaction_id:
        raise PayrollV1Error("only a posted pay run can be corrected; nothing was changed")
    if not preparer or not preparer.strip():
        preparer = actor
    if not reason or not reason.strip():
        raise PayrollV1Error("a correction requires a reason")
    if replacement_results is None:
        if replacement_employees is None or replacement_rules is None:
            raise PayrollV1Error("a correction needs replacement_results or replacement_employees with replacement_rules")
        try:
            computed = run_payroll(f"{original.run_id}-C", original.pay_date, replacement_employees,
                                   preparer, original.year, replacement_rules)
        except PayrollV1Error:
            raise
        results = computed.results
    else:
        results = tuple(replacement_results)
        if not results or not all(isinstance(r, EmployeeResult) for r in results):
            raise PayrollV1Error("replacement_results must contain EmployeeResult values")
    replacement = correction_run(original, results, preparer, reason)
    if any(r.run_id == replacement.run_id for r in load_all_pay_runs(store)):
        raise PayrollV1Error(f"a correction with id {replacement.run_id!r} already exists")
    reversal = reversal_run(original, actor, reason, reversal_date=reversal_date)
    if any(r.run_id == reversal.run_id for r in load_all_pay_runs(store)):
        raise PayrollV1Error(f"a reversal with id {reversal.run_id!r} already exists")
    company_id = store.read().metadata["company_id"]
    posted = post_pay_run(service, path, reversal, accounts, company_id=company_id,
                          expected_generation=expected_generation, actor=actor, approved=approved)
    if posted.journal_status != POSTED or not posted.native_transaction_id:
        raise PayrollV1Error("the reversal could not be posted; the original run was not changed")
    original_done = replace(original, status="replaced", reversed_by=reversal.run_id,
                            replaced_by=replacement.run_id)
    save_pay_run(store, original_done)
    save_pay_run(store, posted)
    save_pay_run(store, replacement)
    return original_done, posted, replacement


def liability_payment_command(payment_id, company_id, *, posted_on, amount,
                              liability_account_id, bank_account_id, description,
                              currency="USD"):
    """Balanced command paying a payroll liability: debit liability, credit bank."""
    if not isinstance(payment_id, str) or not payment_id.strip():
        raise PayrollV1Error("a liability payment needs a payment id")
    try:
        day = date.fromisoformat(str(posted_on))
    except ValueError:
        raise PayrollV1Error("posted_on must be YYYY-MM-DD") from None
    if isinstance(amount, bool):
        raise PayrollV1Error("payment amount must be a positive money amount")
    try:
        value = Decimal(str(amount).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise PayrollV1Error("payment amount must be a positive money amount") from None
    if not value.is_finite() or value <= 0:
        raise PayrollV1Error("payment amount must be greater than zero")
    if value != value.quantize(Decimal("0.01")):
        raise PayrollV1Error("payment amount can have at most two decimal places")
    liability = account_identity(liability_account_id)
    bank = account_identity(bank_account_id)
    if liability == bank:
        raise PayrollV1Error("liability and bank accounts must be different")
    text = description.strip() if isinstance(description, str) else ""
    if not text:
        raise PayrollV1Error("a liability payment needs a description")
    command_id = str(uuid.uuid5(_NAMESPACE, f"{company_id}:liability:{payment_id.strip()}"))
    return PostingCommand(command_id, company_id, day.isoformat(), currency, text,
                          (SplitInput(liability, format(value, "f")),
                           SplitInput(bank, format(-value, "f"))))


def post_liability_payment(service, path, payment_id, *, posted_on, amount,
                           liability_account_id, bank_account_id, description,
                           expected_generation, actor, approved=False):
    """Post a payroll liability payment through the common posting boundary and return its receipt."""
    if service is None:
        raise PayrollV1Error("a liability payment needs a native engine; nothing was posted")
    store = CompanyStore(path)
    refuse_demo_mapping(store)
    metadata = store.read().metadata
    command = liability_payment_command(payment_id, metadata["company_id"], posted_on=posted_on,
                                        amount=amount, liability_account_id=liability_account_id,
                                        bank_account_id=bank_account_id, description=description,
                                        currency=metadata.get("currency", "USD"))
    receipt = service.post(path, command, expected_generation=expected_generation, actor=actor,
                           approved=approved)
    if not getattr(receipt, "native_transaction_id", ""):
        raise PayrollV1Error("native post returned no transaction id")
    return receipt


def approve_saved_pay_run(store, run_id, approver):
    run = saved_run(store, run_id)
    approved = approve_run(run, approver)
    save_pay_run(store, approved)
    return approved

