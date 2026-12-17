"""Post an approved pay run's journal through the common native posting boundary.

The journal lines come from payroll_v1.journal_for_run (exact, balanced). They are converted into
an ordinary PostingCommand and sent through CompanyService.post, which validates it with
validate_posting and publishes only after native read-back. If the native runtime is unavailable,
nothing is posted and the run keeps journal_status "pending native". Any other failure (validation,
native read-back) is raised and the run is not changed.
"""
from dataclasses import replace
from decimal import Decimal
import uuid

from aera.engine import NativeRuntimeUnavailable
from aera.models import PostingCommand, SplitInput
from aera.payroll_v1 import PayrollV1Error, journal_for_run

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
    try:
        receipt = service.post(path, command, expected_generation=expected_generation, actor=actor,
                               approved=approved)
    except NativeRuntimeUnavailable:
        return replace(run, journal_status=PENDING, native_transaction_id="")
    return replace(run, journal_status=POSTED, native_transaction_id=receipt.native_transaction_id)

