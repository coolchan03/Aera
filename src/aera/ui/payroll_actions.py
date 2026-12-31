"""Reversing pay runs and paying what payroll owes. No Qt here."""
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import payroll_v1
from aera.payroll_run_store import load_pay_runs, save_pay_run
from aera.storage import CompanyStore
from aera.ui import book_links, entry_service, services

LIABILITY_ROLES = ("withholding", "state_withholding", "fica", "medicare", "futa", "suta", "deductions", "net_pay")


def liabilities(workspace):
    """(role, account name, amount still owed) from the books, for each mapped payroll account."""
    services.require(workspace, "payroll")
    mapping = services.payroll_accounts(workspace)
    _types, names, _cash = services.company_types(workspace)
    out, listed = [], set()
    for role in LIABILITY_ROLES:
        account = mapping.get(role)
        if account in names and account not in listed:  # one account can serve two roles
            listed.add(account)
            owed = -sum((Decimal(v) for p in entry_service.saved_postings(workspace)
                         for a, v in p["splits"] if a == account), Decimal("0"))
            out.append((role, names[account], owed))
    return out


def pay_liability(workspace, role, amount, paid_from, posted_on):
    services.require(workspace, "payroll")
    services.require(workspace, "post")
    try:
        amount = Decimal(str(amount))
    except InvalidOperation:
        raise ValueError("The payment is not an amount.") from None
    row = next((r for r in liabilities(workspace) if r[0] == role), None)
    if row is None:
        raise ValueError("That payroll account is not set up.")
    if not amount.is_finite() or amount <= 0 or amount > row[2]:
        raise ValueError(f"Pay more than zero and no more than the {row[2]:.2f} owed.")
    command = entry_service.new_register_command(
        workspace, services.payroll_accounts(workspace)[role], book_links.account_id(workspace, paid_from),
        posted_on, f"Payroll payment: {row[1]}", amount, None)
    entry_service.post_command(workspace, command)


def reverse_run(workspace, run_id, posted_on, actor):
    """Mark an approved run reversed. A posted run also gets the opposite journal entry."""
    services.require(workspace, "payroll")
    store = CompanyStore(workspace.path)
    run = next((r for r in load_pay_runs(store) if r.run_id == run_id), None)
    if run is None:
        raise ValueError(f"There is no pay run {run_id!r}.")
    if run.status != "approved":
        raise ValueError(f"Only an approved run can be reversed; this run is {run.status}.")
    day = date.fromisoformat(str(posted_on)).isoformat()
    if run.native_transaction_id:
        services.require(workspace, "post")
        # Undo exactly what was posted; the payroll accounts may have been remapped since.
        posted = next((p for p in entry_service.saved_postings(workspace)
                       if p.get("native_transaction_id") == run.native_transaction_id), None)
        lines = ([(account, Decimal(value)) for account, value in posted["splits"]] if posted else
                 payroll_v1.journal_for_run(run, services.payroll_accounts(workspace)).lines)
        command = entry_service.new_split_command(
            workspace, day, f"Reversal of pay run {run_id} by {actor}",
            [(account, -value, "") for account, value in lines])
        entry_service.post_command(workspace, command)
    save_pay_run(store, replace(run, status="reversed"))
